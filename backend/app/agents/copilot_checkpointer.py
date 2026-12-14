"""
backend/app/agents/copilot_checkpointer.py
Persistent MongoDB-backed LangGraph BaseCheckpointSaver implementation.
Stores serialized checkpoints, channel blobs, and pending writes in MongoDB
collections (`copilot_checkpoints`, `copilot_checkpoint_blobs`,
`copilot_checkpoint_writes`) so user conversations survive restarts and days,
while staying 100% compatible with the in-memory test database in conftest.py.
"""

from __future__ import annotations

import base64
import random
from typing import Any, AsyncIterator, Iterator, Optional, Sequence

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
)

from app.core.database import get_db


def _encode_typed(serde: SerializerProtocol, value: Any) -> dict[str, str]:
    type_tag, payload = serde.dumps_typed(value)
    return {
        "type": type_tag,
        "data": base64.b64encode(payload).decode("ascii"),
    }


def _decode_typed(serde: SerializerProtocol, stored: dict[str, Any]) -> Any:
    type_tag = str(stored.get("type") or "empty")
    if type_tag == "empty":
        return None
    raw = stored.get("data") or ""
    payload = base64.b64decode(raw.encode("ascii")) if isinstance(
        raw, str) else bytes(raw)
    return serde.loads_typed((type_tag, payload))


async def _delete_matching(col: Any, filt: dict[str, Any]) -> None:
    if hasattr(col, "delete_many"):
        await col.delete_many(filt)
        return
    docs = await col.find(filt).to_list(length=None)
    for _ in docs:
        await col.delete_one(filt)


class MongoDBCheckpointSaver(BaseCheckpointSaver[str]):
    """Async-first MongoDB checkpointer for LangGraph conversations."""

    def __init__(self, *, serde: Optional[SerializerProtocol] = None) -> None:
        super().__init__(serde=serde)

    async def _load_blobs(
        self,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> dict[str, Any]:
        db = get_db()
        result: dict[str, Any] = {}
        for channel, version in versions.items():
            doc = await db.copilot_checkpoint_blobs.find_one(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "channel": channel,
                    "version": str(version),
                }
            )
            if not doc or doc.get("type") == "empty":
                continue
            result[channel] = _decode_typed(self.serde, doc)
        return result

    async def _load_writes(
        self,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, Any]]:
        db = get_db()
        docs = (
            await db.copilot_checkpoint_writes.find(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            )
            .sort("idx", 1)
            .to_list(length=500)
        )
        return [
            (
                str(doc["task_id"]),
                str(doc["channel"]),
                _decode_typed(self.serde, doc),
            )
            for doc in docs
        ]

    async def _doc_to_tuple(self, doc: dict[str, Any]) -> CheckpointTuple:
        thread_id = str(doc["thread_id"])
        checkpoint_ns = str(doc.get("checkpoint_ns") or "")
        checkpoint_id = str(doc["checkpoint_id"])
        checkpoint_: Checkpoint = _decode_typed(self.serde, doc["checkpoint"])
        metadata: CheckpointMetadata = _decode_typed(
            self.serde, doc["metadata"])
        channel_values = await self._load_blobs(
            thread_id, checkpoint_ns, checkpoint_.get("channel_versions", {})
        )
        pending_writes = await self._load_writes(thread_id, checkpoint_ns, checkpoint_id)
        parent_id = doc.get("parent_checkpoint_id")

        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint={
                **checkpoint_,
                "channel_values": channel_values,
            },
            metadata=metadata,
            pending_writes=pending_writes,
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": parent_id,
                    }
                }
                if parent_id
                else None
            ),
        )

    async def aget_tuple(self, config: RunnableConfig) -> Optional[CheckpointTuple]:
        db = get_db()
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = get_checkpoint_id(config)

        if checkpoint_id:
            doc = await db.copilot_checkpoints.find_one(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            )
        else:
            docs = (
                await db.copilot_checkpoints.find(
                    {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                    }
                )
                .sort("checkpoint_id", -1)
                .limit(1)
                .to_list(length=1)
            )
            doc = docs[0] if docs else None

        if not doc:
            return None
        return await self._doc_to_tuple(doc)

    async def alist(
        self,
        config: Optional[RunnableConfig],
        *,
        filter: Optional[dict[str, Any]] = None,
        before: Optional[RunnableConfig] = None,
        limit: Optional[int] = None,
    ) -> AsyncIterator[CheckpointTuple]:
        db = get_db()
        query: dict[str, Any] = {}
        if config:
            query["thread_id"] = str(config["configurable"]["thread_id"])
            if "checkpoint_ns" in config["configurable"]:
                query["checkpoint_ns"] = str(
                    config["configurable"]["checkpoint_ns"])
            if cp_id := get_checkpoint_id(config):
                query["checkpoint_id"] = cp_id

        docs = (
            await db.copilot_checkpoints.find(query)
            .sort("checkpoint_id", -1)
            .to_list(length=None)
        )
        before_id = get_checkpoint_id(before) if before else None
        remaining = limit

        for doc in docs:
            if before_id and str(doc["checkpoint_id"]) >= before_id:
                continue
            metadata: CheckpointMetadata = _decode_typed(
                self.serde, doc["metadata"])
            if filter and not all(
                v == metadata.get(k) for k, v in filter.items()
            ):
                continue
            if remaining is not None:
                if remaining <= 0:
                    break
                remaining -= 1
            yield await self._doc_to_tuple(doc)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        db = get_db()
        cp_copy = checkpoint.copy()
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        values: dict[str, Any] = cp_copy.pop(
            "channel_values", {})  # type: ignore[misc]

        for channel, version in new_versions.items():
            encoded_blob = (
                _encode_typed(self.serde, values[channel])
                if channel in values
                else {"type": "empty", "data": ""}
            )
            await db.copilot_checkpoint_blobs.update_one(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "channel": channel,
                    "version": str(version),
                },
                {
                    "$set": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "channel": channel,
                        "version": str(version),
                        **encoded_blob,
                    }
                },
                upsert=True,
            )

        checkpoint_id = str(checkpoint["id"])
        parent_checkpoint_id = config["configurable"].get("checkpoint_id")
        meta_doc = _encode_typed(
            self.serde, get_checkpoint_metadata(config, metadata))
        cp_doc = _encode_typed(self.serde, cp_copy)

        await db.copilot_checkpoints.update_one(
            {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            },
            {
                "$set": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                    "parent_checkpoint_id": parent_checkpoint_id,
                    "checkpoint": cp_doc,
                    "metadata": meta_doc,
                }
            },
            upsert=True,
        )

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        db = get_db()
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(config["configurable"]["checkpoint_id"])

        for idx, (channel, value) in enumerate(writes):
            write_idx = WRITES_IDX_MAP.get(channel, idx)
            existing = await db.copilot_checkpoint_writes.find_one(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                    "task_id": task_id,
                    "idx": write_idx,
                }
            )
            if write_idx >= 0 and existing is not None:
                continue

            encoded = _encode_typed(self.serde, value)
            await db.copilot_checkpoint_writes.update_one(
                {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                    "task_id": task_id,
                    "idx": write_idx,
                },
                {
                    "$set": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": checkpoint_id,
                        "task_id": task_id,
                        "idx": write_idx,
                        "channel": channel,
                        "task_path": task_path,
                        **encoded,
                    }
                },
                upsert=True,
            )

    async def adelete_thread(self, thread_id: str) -> None:
        db = get_db()
        filt = {"thread_id": str(thread_id)}
        await _delete_matching(db.copilot_checkpoints, filt)
        await _delete_matching(db.copilot_checkpoint_blobs, filt)
        await _delete_matching(db.copilot_checkpoint_writes, filt)

    def get_next_version(self, current: Optional[str], channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"

    # Sync methods required by BaseCheckpointSaver ABC (never called in async FastAPI path)
    def get_tuple(self, config: RunnableConfig) -> Optional[CheckpointTuple]:
        raise NotImplementedError(
            "Use async checkpointer methods (aget_tuple).")

    def list(
        self,
        config: Optional[RunnableConfig],
        *,
        filter: Optional[dict[str, Any]] = None,
        before: Optional[RunnableConfig] = None,
        limit: Optional[int] = None,
    ) -> Iterator[CheckpointTuple]:
        raise NotImplementedError("Use async checkpointer methods (alist).")

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        raise NotImplementedError("Use async checkpointer methods (aput).")

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        raise NotImplementedError(
            "Use async checkpointer methods (aput_writes).")
