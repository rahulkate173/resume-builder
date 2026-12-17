"""
backend/app/core/database.py
Async MongoDB connection via Motor with lifespan management.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import Any, AsyncGenerator

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from fastapi import FastAPI

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


def get_client() -> AsyncIOMotorClient:
    if _client is None:
        raise RuntimeError("Database not initialised — call startup() first.")
    return _client


def get_db() -> AsyncIOMotorDatabase:
    if _db is None:
        raise RuntimeError("Database not initialised — call startup() first.")
    return _db


async def startup() -> None:
    """Open connection pool."""
    global _client, _db
    client_kwargs: dict[str, Any] = {
        "maxPoolSize": settings.mongodb_max_pool_size,
        "minPoolSize": settings.mongodb_min_pool_size,
        "serverSelectionTimeoutMS": 15000,
        "connectTimeoutMS": 10000,
    }
    uri_lower = (settings.mongodb_uri or "").lower()
    if uri_lower.startswith("mongodb+srv://") or "tls=true" in uri_lower or "ssl=true" in uri_lower:
        try:
            import certifi

            client_kwargs["tlsCAFile"] = certifi.where()
        except ImportError:
            pass

    _client = AsyncIOMotorClient(
        settings.mongodb_uri,
        **client_kwargs,
    )
    _db = _client[settings.mongodb_db_name]
    await _ensure_indexes()


async def shutdown() -> None:
    """Close connection pool."""
    global _client, _db
    if _client:
        _client.close()
    _client = None
    _db = None


async def _ensure_indexes() -> None:
    """Create necessary MongoDB indexes."""
    db = get_db()
    # users
    await db.users.create_index("username", unique=True)
    await db.users.create_index("email", unique=True)
    await db.users.create_index("github_id", unique=True, sparse=True)
    await db.users.create_index("google_id", unique=True, sparse=True)
    # github_oauth_states
    await db.github_oauth_states.create_index("state_hash", unique=True)
    await db.github_oauth_states.create_index("expires_at", expireAfterSeconds=0)
    # google_oauth_states
    await db.google_oauth_states.create_index("state_hash", unique=True)
    await db.google_oauth_states.create_index("expires_at", expireAfterSeconds=0)
    # profiles
    await db.profiles.create_index("user_id", unique=True)
    # resumes (history)
    await db.resumes.create_index("user_id")
    await db.resumes.create_index([("user_id", 1), ("created_at", -1)])
    # agent_runs
    await db.agent_runs.create_index("user_id")
    await db.agent_runs.create_index([("user_id", 1), ("created_at", -1)])
    # user_secrets
    await db.user_secrets.create_index("user_id", unique=True)
    # gemini_usage_events
    await db.gemini_usage_events.create_index("user_id")
    await db.gemini_usage_events.create_index([("user_id", 1), ("created_at", -1)])
    # copilot threads & persistent LangGraph checkpointer collections
    await db.copilot_threads.create_index("thread_id", unique=True)
    await db.copilot_threads.create_index([("user_id", 1), ("updated_at", -1)])
    # user custom templates
    await db.user_templates.create_index([("user_id", 1), ("template_key", 1)], unique=True)
    await db.user_templates.create_index([("user_id", 1), ("created_at", -1)])
    await db.copilot_checkpoints.create_index(
        [("thread_id", 1), ("checkpoint_ns", 1), ("checkpoint_id", -1)]
    )
    await db.copilot_checkpoint_blobs.create_index(
        [("thread_id", 1), ("checkpoint_ns", 1), ("channel", 1), ("version", 1)]
    )
    await db.copilot_checkpoint_writes.create_index(
        [("thread_id", 1), ("checkpoint_ns", 1), ("checkpoint_id", 1), ("idx", 1)]
    )


async def ping() -> bool:
    """Return True if MongoDB is reachable."""
    try:
        await get_client().admin.command("ping")
        return True
    except Exception:
        return False
