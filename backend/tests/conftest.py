"""
backend/tests/conftest.py
Shared pytest fixtures with automatic in-memory MongoDB fallback when no local Mongo daemon is running.
"""

from __future__ import annotations

import copy
import os
import socket
from types import SimpleNamespace
from typing import Any, AsyncGenerator
from urllib.parse import urlparse

import pytest_asyncio
from bson import ObjectId
from httpx import ASGITransport, AsyncClient

# Set test env before importing app so unit tests stay hermetic and never hit live external LLMs/search
os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017")
os.environ.setdefault("MONGODB_DB_NAME", "resume_builder_test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-testing-only-32chars")
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ.setdefault("GROQ_API_KEY", "")
os.environ.setdefault("TAVILY_API_KEY", "")
os.environ.setdefault("LANGSMITH_TRACING", "false")
os.environ.setdefault("DEBUG", "true")

from app.core import database as db_module
from app.core.config import get_settings
from app.core.database import _ensure_indexes, get_db, shutdown, startup
from app.main import app


def _matches_filter(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
    for key, expected in (filt or {}).items():
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$ne" in expected and actual == expected["$ne"]:
                return False
        else:
            if actual != expected:
                return False
    return True


def _apply_projection(doc: dict[str, Any], projection: dict[str, int] | None) -> dict[str, Any]:
    copied = copy.deepcopy(doc)
    if not projection:
        return copied
    include_keys = {k for k, v in projection.items() if v}
    exclude_keys = {k for k, v in projection.items() if not v}
    if include_keys:
        out = {k: copied[k] for k in include_keys if k in copied}
        if "_id" in copied and projection.get("_id", 1):
            out["_id"] = copied["_id"]
        return out
    for k in exclude_keys:
        copied.pop(k, None)
    return copied


class _InMemoryCursor:
    def __init__(self, docs: list[dict[str, Any]], projection: dict[str, int] | None = None):
        self._docs = docs
        self._projection = projection
        self._sorts: list[tuple[str, int]] = []
        self._skip = 0
        self._limit: int | None = None

    def sort(self, key_or_list, direction: int = 1):
        if isinstance(key_or_list, list):
            self._sorts = list(key_or_list)
        else:
            self._sorts = [(key_or_list, direction)]
        return self

    def skip(self, n: int):
        self._skip = n
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        items = list(self._docs)
        for field, direction in reversed(self._sorts):
            items.sort(key=lambda d: d.get(field) or "", reverse=(direction < 0))
        if self._skip:
            items = items[self._skip:]
        effective_limit = self._limit if self._limit is not None else length
        if effective_limit is not None:
            items = items[:effective_limit]
        return [_apply_projection(d, self._projection) for d in items]


class _InMemoryCollection:
    def __init__(self):
        self._docs: list[dict[str, Any]] = []
        self._unique_fields: list[str] = []

    async def create_index(self, keys, unique: bool = False, **_kwargs):
        if unique and isinstance(keys, str) and keys not in self._unique_fields:
            self._unique_fields.append(keys)

    async def drop(self):
        self._docs.clear()

    async def find_one(self, filt: dict[str, Any] | None = None, projection: dict[str, int] | None = None, sort=None):
        matches = [d for d in self._docs if _matches_filter(d, filt or {})]
        if sort:
            for field, direction in reversed(sort):
                matches.sort(key=lambda d: d.get(field) or "", reverse=(direction < 0))
        if not matches:
            return None
        return _apply_projection(matches[0], projection)

    def find(self, filt: dict[str, Any] | None = None, projection: dict[str, int] | None = None):
        matches = [d for d in self._docs if _matches_filter(d, filt or {})]
        return _InMemoryCursor(matches, projection)

    async def insert_one(self, doc: dict[str, Any]):
        item = copy.deepcopy(doc)
        item.setdefault("_id", ObjectId())
        for uf in self._unique_fields:
            val = item.get(uf)
            if val is not None and any(d.get(uf) == val for d in self._docs):
                raise RuntimeError(f"Duplicate key for unique field '{uf}'")
        self._docs.append(item)
        return SimpleNamespace(inserted_id=item["_id"], acknowledged=True)

    async def update_one(self, filt: dict[str, Any], update: dict[str, Any], upsert: bool = False):
        target = next((d for d in self._docs if _matches_filter(d, filt)), None)
        if target is None:
            if not upsert:
                return SimpleNamespace(matched_count=0, modified_count=0, acknowledged=True)
            target = {k: v for k, v in filt.items() if not isinstance(v, dict)}
            target.setdefault("_id", ObjectId())
            for k, v in (update.get("$setOnInsert") or {}).items():
                target[k] = copy.deepcopy(v)
            self._docs.append(target)

        for k, v in (update.get("$set") or {}).items():
            if "." in k:
                parts = k.split(".")
                cur = target
                for part in parts[:-1]:
                    if not isinstance(cur.get(part), dict):
                        cur[part] = {}
                    cur = cur[part]
                cur[parts[-1]] = copy.deepcopy(v)
            else:
                target[k] = copy.deepcopy(v)
        for k, delta in (update.get("$inc") or {}).items():
            target[k] = (target.get(k) or 0) + delta
        return SimpleNamespace(matched_count=1, modified_count=1, acknowledged=True)

    async def delete_one(self, filt: dict[str, Any]):
        for idx, doc in enumerate(self._docs):
            if _matches_filter(doc, filt):
                self._docs.pop(idx)
                return SimpleNamespace(deleted_count=1, acknowledged=True)
        return SimpleNamespace(deleted_count=0, acknowledged=True)

    async def count_documents(self, filt: Optional[dict[str, Any]] = None) -> int:
        f = filt or {}
        return sum(1 for doc in self._docs if _matches_filter(doc, f))


class _InMemoryDatabase:
    def __init__(self):
        self._collections: dict[str, _InMemoryCollection] = {}

    def __getattr__(self, name: str) -> _InMemoryCollection:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._collections:
            self._collections[name] = _InMemoryCollection()
        return self._collections[name]


class _InMemoryClient:
    class _Admin:
        async def command(self, cmd: str):
            return {"ok": 1, "cmd": cmd}

    def __init__(self):
        self.admin = self._Admin()
        self._dbs: dict[str, _InMemoryDatabase] = {}

    def __getitem__(self, name: str) -> _InMemoryDatabase:
        if name not in self._dbs:
            self._dbs[name] = _InMemoryDatabase()
        return self._dbs[name]

    def close(self):
        self._dbs.clear()


def _localhost_mongo_unreachable(uri: str) -> bool:
    parsed = urlparse(uri)
    host = parsed.hostname or ""
    if host not in ("localhost", "127.0.0.1"):
        return False
    port = parsed.port or 27017
    try:
        with socket.create_connection((host, port), timeout=0.35):
            return False
    except OSError:
        return True


@pytest_asyncio.fixture(scope="session")
async def db_setup():
    settings = get_settings()
    using_memory = False
    if _localhost_mongo_unreachable(settings.mongodb_uri):
        using_memory = True
        client = _InMemoryClient()
        db_module._client = client
        db_module._db = client[settings.mongodb_db_name]
        await _ensure_indexes()
    else:
        try:
            await startup()
        except Exception:
            using_memory = True
            client = _InMemoryClient()
            db_module._client = client
            db_module._db = client[settings.mongodb_db_name]
            await _ensure_indexes()

    database = get_db()
    yield

    await database.users.drop()
    await database.profiles.drop()
    await database.resumes.drop()
    await database.agent_runs.drop()
    await database.user_secrets.drop()
    await database.gemini_usage_events.drop()
    await database.github_oauth_states.drop()
    if not using_memory:
        await shutdown()


@pytest_asyncio.fixture
async def client(db_setup) -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict:
    """Register a test user and return Bearer auth headers."""
    reg_resp = await client.post("/api/v1/auth/register", json={
        "username": "testuser",
        "email": "test@example.com",
        "password": "TestPass123!",
    })
    # May already exist — try login instead
    if reg_resp.status_code not in (200, 201):
        login_resp = await client.post("/api/v1/auth/login", json={
            "username": "testuser",
            "password": "TestPass123!",
        })
        token = login_resp.json()["access_token"]
    else:
        token = reg_resp.json()["access_token"]

    return {"Authorization": f"Bearer {token}"}
