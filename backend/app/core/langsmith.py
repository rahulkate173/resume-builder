"""
backend/app/core/langsmith.py
Centralized LangSmith tracing configuration and LangGraph/LangChain helpers.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from langsmith import get_current_run_tree, traceable, tracing_context

from app.core.config import get_settings

_SKILLS_MD_PATH = Path(__file__).resolve().parent.parent / "agents" / "Skills.md"


def configure_langsmith_env(settings_obj: Any = None) -> bool:
    """
    Synchronize LangSmith environment variables from Settings so LangChain,
    LangGraph, and @traceable spans emit traces whenever tracing is enabled.
    Returns True when LangSmith tracing is active.
    """
    settings = settings_obj or get_settings()

    tracing_enabled = bool(getattr(settings, "langsmith_tracing", False))
    env_tracing = os.environ.get("LANGSMITH_TRACING", "").strip().lower()
    env_v2 = os.environ.get("LANGCHAIN_TRACING_V2", "").strip().lower()
    if env_tracing in ("true", "1", "yes") or env_v2 in ("true", "1", "yes"):
        tracing_enabled = True

    api_key = (
        getattr(settings, "langsmith_api_key", None)
        or os.environ.get("LANGSMITH_API_KEY")
        or os.environ.get("LANGCHAIN_API_KEY")
    )
    project = (
        getattr(settings, "langsmith_project", None)
        or os.environ.get("LANGSMITH_PROJECT")
        or os.environ.get("LANGCHAIN_PROJECT")
        or "resume-builder"
    )
    endpoint = (
        getattr(settings, "langsmith_endpoint", None)
        or os.environ.get("LANGSMITH_ENDPOINT")
    )

    if tracing_enabled:
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
        if api_key:
            os.environ.setdefault("LANGSMITH_API_KEY", str(api_key))
        if project:
            os.environ.setdefault("LANGSMITH_PROJECT", str(project))
        if endpoint:
            os.environ.setdefault("LANGSMITH_ENDPOINT", str(endpoint))

    return tracing_enabled and bool(api_key)


def build_langgraph_trace_config(
    *,
    run_name: str,
    user_id: str = "",
    thread_id: Optional[str] = None,
    tags: Optional[list[str]] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build a LangGraph runnable config with LangSmith run_name, tags, metadata, and optional thread_id."""
    merged_tags = list(dict.fromkeys(["resume-builder", "multi-agent", *(tags or [])]))
    merged_meta: dict[str, Any] = {
        "app": "ai-resume-builder",
        **({"user_id": user_id} if user_id else {}),
        **(metadata or {}),
    }
    config: dict[str, Any] = {
        "run_name": run_name,
        "tags": merged_tags,
        "metadata": merged_meta,
    }
    if thread_id:
        config["configurable"] = {"thread_id": thread_id}
    return config


def get_current_langsmith_run_id() -> Optional[str]:
    """Return the active LangSmith run ID as a string, or None when untraced."""
    try:
        tree = get_current_run_tree()
        if tree is not None and getattr(tree, "id", None) is not None:
            return str(tree.id)
    except Exception:
        pass
    return None


@lru_cache(maxsize=1)
def _read_skills_md_cached(path_str: str) -> str:
    path = Path(path_str)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    return ""


@traceable(name="load_skills_md", run_type="retriever")
def load_resume_skills_md(custom_path: Optional[Path] = None) -> str:
    """Load the `Skills.md` (`resume.md`) agent specification for Gemini."""
    target = custom_path or _SKILLS_MD_PATH
    if custom_path is not None:
        return target.read_text(encoding="utf-8").strip() if target.exists() else ""
    return _read_skills_md_cached(str(target))


__all__ = [
    "build_langgraph_trace_config",
    "configure_langsmith_env",
    "get_current_langsmith_run_id",
    "load_resume_skills_md",
    "traceable",
    "tracing_context",
]
