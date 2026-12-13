"""
backend/app/services/supermemory_service.py
Async httpx client wrapper for Supermemory semantic caching of GitHub repository briefs.
Gracefully degrades to no-op / empty results if Supermemory is unconfigured or unreachable.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

import httpx

from app.core.config import get_settings
from app.core.langsmith import traceable
from app.services.github_oauth_service import sanitize_repo_context_text
from app.services.secrets_service import (
    get_active_supermemory_context,
    get_effective_supermemory_api_key,
    resolve_user_supermemory_context,
)

logger = logging.getLogger(__name__)


def _sanitize_custom_id(user_id: str, full_name: str) -> str:
    """
    Supermemory /v3/documents customId only allows alphanumeric, hyphens, underscores, and colons.
    Convert `/` in `owner/repo` to `__` and replace any other disallowed characters with `_`.
    """
    raw = f"{user_id}:{full_name.replace('/', '__')}"
    return re.sub(r"[^A-Za-z0-9_:-]", "_", raw)


def _strip_client_cls_from_trace(inputs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in inputs.items() if k != "client_cls"}


async def _resolve_api_key(user_id: Optional[str]) -> Optional[str]:
    ctx = get_active_supermemory_context()
    if ctx is not None:
        return ctx.api_key
    if user_id:
        resolved = await resolve_user_supermemory_context(user_id)
        if resolved.api_key:
            return resolved.api_key
    return get_effective_supermemory_api_key(get_settings())


def _extract_summary_from_content(content: str) -> str:
    if not content:
        return ""
    match = re.search(r"(?is)\bSummary:\s*(.+)$", content)
    if match:
        return match.group(1).strip()
    return content.strip()


@traceable(
    name="supermemory_upsert_repo",
    run_type="tool",
    process_inputs=_strip_client_cls_from_trace,
)
async def upsert_repo_memory(
    user_id: str,
    repo: dict[str, Any],
    distilled_summary: str,
    *,
    client_cls: Any = None,
) -> bool:
    """
    Upsert a distilled GitHub repository brief into Supermemory (`POST /v3/documents`)
    scoped by `user:<user_id>` and `github_repo` container tags.
    """
    api_key = await _resolve_api_key(user_id)
    if not api_key or not user_id:
        return False

    settings = get_settings()
    full_name = str(repo.get("full_name") or repo.get("name") or "").strip()
    if not full_name:
        return False

    name = str(repo.get("name") or full_name.split("/")[-1]).strip()
    url = str(repo.get("url") or repo.get("html_url") or f"https://github.com/{full_name}").strip()
    stars = int(repo.get("stars", repo.get("stargazers_count", 0)) or 0)
    pushed_at = str(repo.get("pushed_at") or "").strip()
    has_readme = bool(repo.get("has_readme", False))
    primary_language = str(repo.get("primary_language") or repo.get("language") or "").strip()
    languages = [str(x) for x in (repo.get("languages") or []) if isinstance(x, str) and x.strip()]
    skills = [str(x) for x in (repo.get("skills") or []) if isinstance(x, str) and x.strip()]
    topics = [str(x) for x in (repo.get("topics") or []) if isinstance(x, str) and x.strip()]

    stack_items = list(dict.fromkeys([*languages, *([primary_language] if primary_language else []), *skills, *topics]))
    stack_str = ", ".join(stack_items[:12]) or "General"
    clean_summary = sanitize_repo_context_text(distilled_summary, max_chars=1200)

    content = (
        f"Project: {name} | Stars: {stars} | Last Updated: {pushed_at or 'unknown'} | Stack: {stack_str}\n"
        f"Summary: {clean_summary}"
    )

    payload = {
        "customId": _sanitize_custom_id(user_id, full_name),
        "containerTags": [f"user:{user_id}", "github_repo"],
        "metadata": {
            "repo_name": name,
            "full_name": full_name,
            "url": url,
            "stars": stars,
            "pushed_at": pushed_at,
            "has_readme": has_readme,
            "primary_language": primary_language,
            "private": bool(repo.get("private", False)),
            "skills": skills[:12],
        },
        "content": content,
    }

    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        ) as client:
            resp = await client.post(
                f"{settings.supermemory_base_url}/v3/documents",
                json=payload,
            )
            if not (200 <= resp.status_code < 300):
                logger.warning(
                    "Supermemory upsert failed (%s) for %s: %s",
                    resp.status_code,
                    full_name,
                    getattr(resp, "text", "")[:200],
                )
            return 200 <= resp.status_code < 300
    except Exception as exc:
        logger.warning("Supermemory upsert error for %s: %s", full_name, exc)
        return False


@traceable(
    name="supermemory_search_repos",
    run_type="retriever",
    process_inputs=_strip_client_cls_from_trace,
)
async def search_relevant_repos(
    user_id: str,
    jd_query: str,
    limit: int = 8,
    *,
    client_cls: Any = None,
) -> list[dict[str, Any]]:
    """
    Search Supermemory (`POST /v3/search`) scoped to `user:<user_id>` and `github_repo`,
    returning up to `limit` ranked project contexts with metadata.
    Returns `[]` cleanly when unconfigured or on error.
    """
    api_key = await _resolve_api_key(user_id)
    if not api_key or not user_id or not (jd_query or "").strip():
        return []

    settings = get_settings()
    effective_client = client_cls or httpx.AsyncClient
    payload = {
        "q": jd_query.strip()[:2000],
        "containerTags": [f"user:{user_id}", "github_repo"],
        "limit": max(1, int(limit)),
    }

    try:
        async with effective_client(
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        ) as client:
            resp = await client.post(
                f"{settings.supermemory_base_url}/v3/search",
                json=payload,
            )
            if resp.status_code < 200 or resp.status_code >= 300:
                logger.warning(
                    "Supermemory search failed (%s) for user %s: %s",
                    resp.status_code,
                    user_id,
                    getattr(resp, "text", "")[:200],
                )
                return []
            data = resp.json()
    except Exception as exc:
        logger.warning("Supermemory search error for user %s: %s", user_id, exc)
        return []

    raw_items: list[Any]
    if isinstance(data, dict):
        raw_items = data.get("results") or data.get("memories") or []
    elif isinstance(data, list):
        raw_items = data
    else:
        raw_items = []

    if not isinstance(raw_items, list):
        return []

    normalized: list[dict[str, Any]] = []
    for item in raw_items[:limit]:
        if not isinstance(item, dict):
            continue
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        chunks = item.get("chunks") if isinstance(item.get("chunks"), list) else []
        chunk_text = ""
        if chunks and isinstance(chunks[0], dict):
            chunk_text = str(chunks[0].get("content") or chunks[0].get("text") or "")
        raw_content = str(
            item.get("memory")
            or item.get("content")
            or chunk_text
            or ""
        )
        summary_text = sanitize_repo_context_text(
            _extract_summary_from_content(raw_content),
            max_chars=800,
        )

        full_name = str(meta.get("full_name") or "").strip()
        if not full_name:
            raw_doc_id = item.get("customId") or item.get("documentId") or ""
            if isinstance(raw_doc_id, str) and ":" in raw_doc_id:
                full_name = raw_doc_id.split(":", 1)[1].strip().replace("__", "/")
        name = str(meta.get("repo_name") or (full_name.split("/")[-1] if full_name else "")).strip()
        if not name:
            continue

        primary_lang = str(meta.get("primary_language") or "").strip()
        skills = [str(s) for s in (meta.get("skills") or []) if isinstance(s, str)]
        similarity = float(
            item.get("similarity")
            if item.get("similarity") is not None
            else item.get("score") or 0.0
        )

        normalized.append(
            {
                "name": name,
                "full_name": full_name or name,
                "url": str(meta.get("url") or (f"https://github.com/{full_name}" if full_name else "")),
                "stars": int(meta.get("stars") or 0),
                "pushed_at": str(meta.get("pushed_at") or ""),
                "has_readme": bool(meta.get("has_readme", False)),
                "primary_language": primary_lang,
                "language": primary_lang,
                "languages": [primary_lang] if primary_lang else [],
                "skills": skills,
                "topics": skills,
                "private": bool(meta.get("private", False)),
                "description": summary_text,
                "context_summary": summary_text,
                "supermemory_score": max(0.0, min(1.0, similarity)),
                "source": "supermemory",
            }
        )

    return normalized


async def delete_user_repo_memories(
    user_id: str,
    *,
    client_cls: Any = None,
) -> bool:
    """
    Delete all Supermemory documents tagged with `user:<user_id>` when the user
    disconnects GitHub (`DELETE /api/v1/auth/github` or `/api/v1/github/oauth/connection`).
    """
    api_key = await _resolve_api_key(user_id)
    if not api_key or not user_id:
        return False

    settings = get_settings()
    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        ) as client:
            resp = await client.request(
                "DELETE",
                f"{settings.supermemory_base_url}/v3/documents/bulk",
                json={"containerTags": [f"user:{user_id}"]},
            )
            return 200 <= resp.status_code < 300
    except Exception:
        return False
