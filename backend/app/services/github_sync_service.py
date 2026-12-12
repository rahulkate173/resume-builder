"""
backend/app/services/github_sync_service.py
All-repo GitHub sync with noise gate, pushed_at delta caching, artifact fetch
(languages, primary dependency manifest, README.md/readme.md), Groq distillation
with deterministic fallback, MongoDB profile caching, and Supermemory upsert.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import get_settings
from app.core.database import get_db
from app.core.langsmith import configure_langsmith_env, traceable
from app.services.github_oauth_service import (
    GITHUB_API_BASE,
    GitHubOAuthError,
    _raise_for_github_api_error,
    sanitize_repo_context_text,
)
from app.services.secrets_service import (
    get_active_groq_context,
    use_user_github_context,
    use_user_groq_context,
    use_user_supermemory_context,
)
from app.services.supermemory_service import upsert_repo_memory

MANIFEST_CANDIDATES = (
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "Cargo.toml",
    "go.mod",
)
README_CANDIDATES = ("README.md", "readme.md")

_DISTILL_SYSTEM = (
    "You compress a GitHub repository's metadata, manifest, and README into a concise "
    "resume-ready technical brief. Return ONLY JSON:\n"
    '{"summary": "<at most 4 concise factual sentences describing architecture, stack, and purpose>", '
    '"skills": ["<up to 10 concrete technical skills/frameworks/languages>"]}\n'
    "Rules: never invent metrics or features, never include secrets or tokens."
)


def _decode_github_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    raw = payload.get("content")
    if not raw or not isinstance(raw, str):
        return ""
    try:
        return base64.b64decode(raw, validate=False).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _extract_skills_from_artifacts(
    *,
    languages: list[str],
    topics: list[str],
    manifest_name: str,
    manifest_text: str,
) -> list[str]:
    skills: list[str] = []
    for item in [*languages, *topics]:
        cleaned = str(item or "").strip()
        if cleaned and cleaned not in skills:
            skills.append(cleaned)

    if manifest_text:
        if manifest_name == "package.json":
            try:
                pkg = json.loads(manifest_text)
                if isinstance(pkg, dict):
                    deps = {
                        **(pkg.get("dependencies") or {}),
                        **(pkg.get("devDependencies") or {}),
                    }
                    for dep_name in list(deps.keys())[:10]:
                        clean_dep = str(dep_name).lstrip("@").split("/")[-1].strip()
                        if clean_dep and clean_dep not in skills:
                            skills.append(clean_dep)
            except Exception:
                pass
        elif manifest_name in ("requirements.txt", "pyproject.toml"):
            for line in manifest_text.splitlines()[:40]:
                stripped = line.strip().strip('"').strip("'").strip(",")
                if not stripped or stripped.startswith(("#", "[", "-", "requires")):
                    continue
                pkg_name = re.split(r"[=<>!~\[;\s]", stripped, maxsplit=1)[0].strip()
                if pkg_name and len(pkg_name) <= 32 and re.match(r"^[A-Za-z0-9_.-]+$", pkg_name):
                    if pkg_name not in skills:
                        skills.append(pkg_name)
        elif manifest_name == "go.mod":
            for match in re.findall(r"^\s*([a-zA-Z0-9.-]+/[A-Za-z0-9_./-]+)\s+v", manifest_text, re.MULTILINE)[:8]:
                mod_name = match.split("/")[-1]
                if mod_name and mod_name not in skills:
                    skills.append(mod_name)
        elif manifest_name == "Cargo.toml":
            for match in re.findall(r"^\s*([A-Za-z0-9_-]+)\s*=", manifest_text, re.MULTILINE)[:10]:
                if match not in ("name", "version", "edition", "authors", "description", "license") and match not in skills:
                    skills.append(match)

    return skills[:12]


def _deterministic_distill_repo(
    *,
    repo: dict[str, Any],
    languages: list[str],
    manifest_name: str,
    manifest_text: str,
    readme_text: str,
) -> tuple[str, list[str]]:
    name = str(repo.get("name") or "").strip()
    desc = sanitize_repo_context_text(repo.get("description") or "", max_chars=260)
    topics = [str(t) for t in (repo.get("topics") or []) if isinstance(t, str)]
    skills = _extract_skills_from_artifacts(
        languages=languages,
        topics=topics,
        manifest_name=manifest_name,
        manifest_text=manifest_text,
    )
    clean_readme = sanitize_repo_context_text(readme_text, max_chars=650)

    sentences: list[str] = []
    if desc:
        sentences.append(desc.rstrip(".") + ".")
    elif name:
        sentences.append(f"{name} is a software repository.")

    if languages or skills:
        stack_preview = ", ".join(list(dict.fromkeys([*languages, *skills]))[:6])
        sentences.append(f"Built with {stack_preview}.")

    if clean_readme:
        readme_parts = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", clean_readme)
            if s.strip() and len(s.strip()) > 15
        ]
        for part in readme_parts:
            if len(sentences) >= 4:
                break
            if desc and part.lower().startswith(desc[:25].lower()):
                continue
            sentences.append(part.rstrip(".") + ".")
        if len(sentences) < 3 and not readme_parts:
            sentences.append(clean_readme[:220].rstrip(".") + ".")

    if manifest_name and len(sentences) < 4:
        sentences.append(f"Configured with {manifest_name} dependency management.")

    summary = sanitize_repo_context_text(" ".join(sentences[:4]), max_chars=700)
    return summary, skills


@traceable(name="groq_repo_distiller", run_type="chain")
async def distill_repo_brief_with_groq(
    *,
    user_id: str,
    repo: dict[str, Any],
    languages: list[str],
    manifest_name: str,
    manifest_text: str,
    readme_text: str,
) -> tuple[str, list[str]]:
    """
    Compress repository artifacts into a 4-sentence technical brief + extracted skill tags
    using Groq (`qwen/qwen3.8-27b`), falling back deterministically if Groq is unconfigured or errors.
    """
    det_summary, det_skills = _deterministic_distill_repo(
        repo=repo,
        languages=languages,
        manifest_name=manifest_name,
        manifest_text=manifest_text,
        readme_text=readme_text,
    )

    settings = get_settings()
    async with use_user_groq_context(user_id):
        ctx = get_active_groq_context()
        api_key = (ctx.api_key if ctx and ctx.api_key else None) or getattr(
            settings, "groq_api_key", None
        )
        if not api_key or (ctx and ctx.is_blocked):
            return det_summary, det_skills

        model_name = (
            (ctx.model if ctx and ctx.model else None)
            or getattr(settings, "groq_agent_model", "qwen/qwen3.8-27b")
        )
        base_url = getattr(settings, "groq_base_url", "https://api.groq.com")
        timeout = float(getattr(settings, "groq_timeout_seconds", 30.0))

        user_prompt = (
            f"Repository: {repo.get('full_name') or repo.get('name')}\n"
            f"Description: {sanitize_repo_context_text(repo.get('description') or '', max_chars=240)}\n"
            f"Languages: {', '.join(languages) or 'Unknown'}\n"
            f"Topics: {', '.join(repo.get('topics') or [])}\n"
            f"Manifest ({manifest_name or 'none'}):\n"
            f"{sanitize_repo_context_text(manifest_text, max_chars=600)}\n"
            f"README excerpt:\n"
            f"{sanitize_repo_context_text(readme_text, max_chars=1000)}\n"
        )

        try:
            from langchain_groq import ChatGroq

            configure_langsmith_env(settings)
            llm = ChatGroq(
                api_key=api_key,
                model=model_name,
                base_url=base_url,
                temperature=0.1,
                max_tokens=320,
                timeout=timeout,
                max_retries=1,
            )
            repo_name = str(repo.get("full_name") or repo.get("name") or "")
            msg = await llm.ainvoke(
                [SystemMessage(content=_DISTILL_SYSTEM), HumanMessage(content=user_prompt)],
                config={
                    "run_name": "groq:repo_distiller",
                    "tags": ["groq", "repo_distiller"],
                    "metadata": {"user_id": user_id, "repo": repo_name, "model": model_name},
                },
            )
            raw_text = str(getattr(msg, "content", "") or "")
            raw_text = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE)
            match = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if not match:
                return det_summary, det_skills
            parsed = json.loads(match.group())
            if not isinstance(parsed, dict):
                return det_summary, det_skills

            summary = sanitize_repo_context_text(str(parsed.get("summary") or ""), max_chars=700)
            raw_skills = parsed.get("skills")
            skills = (
                [str(s).strip() for s in raw_skills if isinstance(s, str) and s.strip()][:12]
                if isinstance(raw_skills, list)
                else det_skills
            )
            if not summary or len(summary) < 20:
                return det_summary, skills or det_skills
            return summary, skills or det_skills
        except Exception:
            return det_summary, det_skills


async def _fetch_repo_artifacts(
    client: Any,
    full_name: str,
) -> tuple[list[str], str, str, bool, str, bool]:
    """
    Fetch languages, primary dependency manifest, and README.md (or readme.md).
    Returns (languages, manifest_name, manifest_text, has_manifest, readme_text, has_readme).
    """
    languages: list[str] = []
    lang_resp = await client.get(f"{GITHUB_API_BASE}/repos/{full_name}/languages")
    if lang_resp.status_code == 200:
        lang_json = lang_resp.json()
        if isinstance(lang_json, dict):
            languages = [str(k) for k in list(lang_json.keys())[:8]]

    manifest_name = ""
    manifest_text = ""
    has_manifest = False
    for candidate in MANIFEST_CANDIDATES:
        m_resp = await client.get(f"{GITHUB_API_BASE}/repos/{full_name}/contents/{candidate}")
        if m_resp.status_code == 200:
            manifest_name = candidate
            manifest_text = _decode_github_content(m_resp.json())[:2000]
            has_manifest = True
            break

    readme_text = ""
    has_readme = False
    for readme_file in README_CANDIDATES:
        r_resp = await client.get(f"{GITHUB_API_BASE}/repos/{full_name}/contents/{readme_file}")
        if r_resp.status_code == 200:
            readme_text = _decode_github_content(r_resp.json())[:3000]
            has_readme = True
            break

    return languages, manifest_name, manifest_text, has_manifest, readme_text, has_readme


@traceable(name="github_sync_worker", run_type="chain")
async def sync_user_github_repositories(
    user_id: str,
    *,
    include_private: bool = True,
    include_forks: bool = False,
    repo_full_names: Optional[list[str]] = None,
    client_cls: Any = None,
    supermemory_client_cls: Any = None,
) -> dict[str, Any]:
    """
    Paginate all user-owned GitHub repositories (`type=owner`) — or filter to `repo_full_names`
    (selected repos) — apply the noise gate and `pushed_at` delta check, process them one by one
    via Groq distiller into 4-sentence briefs, cache in MongoDB `profiles`, and upsert into Supermemory.
    """
    configure_langsmith_env(get_settings())
    async with use_user_github_context(user_id) as gh_ctx, use_user_supermemory_context(user_id):
        token = gh_ctx.access_token
        if not token:
            raise GitHubOAuthError(
                401,
                "github_not_connected",
                "GitHub is not connected. Authorize GitHub to sync your repositories.",
            )

        db = get_db()
        profile = await db.profiles.find_one({"user_id": user_id}) or {}
        sync_state: dict[str, dict[str, Any]] = dict(profile.get("github_sync_state") or {})

        raw_cached = profile.get("github_synced_repos") or []
        cached_by_name: dict[str, dict[str, Any]] = {}
        if isinstance(raw_cached, list):
            for item in raw_cached:
                if isinstance(item, dict) and item.get("full_name"):
                    cached_by_name[str(item["full_name"])] = item
        elif isinstance(raw_cached, dict):
            cached_by_name = dict(raw_cached)

        effective_client = client_cls or httpx.AsyncClient
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
        }

        discovered_repos: list[dict[str, Any]] = []
        try:
            async with effective_client(timeout=20.0, headers=headers) as client:
                for page in range(1, 11):
                    resp = await client.get(
                        f"{GITHUB_API_BASE}/user/repos",
                        params={
                            "type": "owner",
                            "sort": "pushed",
                            "per_page": 100,
                            "page": page,
                        },
                    )
                    _raise_for_github_api_error(resp, context_label="GitHub repository sync")
                    page_items = resp.json()
                    if not isinstance(page_items, list):
                        raise GitHubOAuthError(
                            502,
                            "github_invalid_response",
                            "GitHub returned an unexpected repository list during sync.",
                        )
                    discovered_repos.extend(r for r in page_items if isinstance(r, dict))
                    if len(page_items) < 100:
                        break

                synced_count = 0
                supermemory_upserted = 0
                skipped_unchanged = 0
                skipped_noise = 0
                skipped_no_artifacts = 0
                now_iso = datetime.now(timezone.utc).isoformat()

                selected_filter = (
                    {name.strip().lower() for name in repo_full_names if isinstance(name, str) and name.strip()}
                    if repo_full_names
                    else None
                )

                for repo in discovered_repos:
                    full_name = str(repo.get("full_name") or "").strip()
                    if not full_name:
                        continue
                    if selected_filter is not None and full_name.lower() not in selected_filter:
                        continue
                    if not include_private and repo.get("private"):
                        skipped_noise += 1
                        continue
                    if (repo.get("fork") and not include_forks) or repo.get("archived") or int(repo.get("size") or 0) == 0:
                        skipped_noise += 1
                        continue

                    pushed_at = str(repo.get("pushed_at") or "").strip()
                    prev_entry = sync_state.get(full_name)
                    if (
                        isinstance(prev_entry, dict)
                        and pushed_at
                        and prev_entry.get("pushed_at") == pushed_at
                        and full_name in cached_by_name
                    ):
                        skipped_unchanged += 1
                        continue

                    (
                        languages,
                        manifest_name,
                        manifest_text,
                        has_manifest,
                        readme_text,
                        has_readme,
                    ) = await _fetch_repo_artifacts(client, full_name)

                    if not has_readme and not has_manifest:
                        skipped_no_artifacts += 1
                        continue

                    brief, skills = await distill_repo_brief_with_groq(
                        user_id=user_id,
                        repo=repo,
                        languages=languages,
                        manifest_name=manifest_name,
                        manifest_text=manifest_text,
                        readme_text=readme_text,
                    )

                    primary_lang = str(repo.get("language") or (languages[0] if languages else "")).strip()
                    stars = int(repo.get("stargazers_count") or 0)
                    url = str(repo.get("html_url") or f"https://github.com/{full_name}").strip()
                    name = str(repo.get("name") or full_name.split("/")[-1]).strip()

                    brief_record = {
                        "name": name,
                        "full_name": full_name,
                        "url": url,
                        "description": brief,
                        "context_summary": brief,
                        "summary": brief,
                        "primary_language": primary_lang,
                        "language": primary_lang,
                        "languages": languages,
                        "skills": skills,
                        "topics": list(dict.fromkeys([*(repo.get("topics") or []), *skills]))[:12],
                        "stars": stars,
                        "pushed_at": pushed_at,
                        "has_readme": has_readme,
                        "has_manifest": has_manifest,
                        "manifest_file": manifest_name,
                        "private": bool(repo.get("private", False)),
                        "synced_at": now_iso,
                    }

                    sync_state[full_name] = {
                        "pushed_at": pushed_at,
                        "synced_at": now_iso,
                        "has_readme": has_readme,
                        "has_manifest": has_manifest,
                    }
                    cached_by_name[full_name] = brief_record
                    synced_count += 1

                    upserted = await upsert_repo_memory(
                        user_id,
                        brief_record,
                        brief,
                        client_cls=supermemory_client_cls,
                    )
                    if upserted:
                        supermemory_upserted += 1
        except GitHubOAuthError:
            raise
        except httpx.RequestError as exc:
            raise GitHubOAuthError(502, "github_unreachable", "Could not reach GitHub API during sync.") from exc
        except ValueError as exc:
            raise GitHubOAuthError(502, "github_invalid_response", "GitHub returned invalid JSON during sync.") from exc

        ordered_briefs = sorted(
            cached_by_name.values(),
            key=lambda r: str(r.get("pushed_at") or ""),
            reverse=True,
        )

        await db.profiles.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "user_id": user_id,
                    "github_sync_state": sync_state,
                    "github_synced_repos": ordered_briefs,
                    "updated_at": datetime.now(timezone.utc).replace(tzinfo=None),
                }
            },
            upsert=True,
        )

        return {
            "status": "completed",
            "total_discovered": len(discovered_repos),
            "synced": synced_count,
            "supermemory_upserted": supermemory_upserted,
            "skipped_unchanged": skipped_unchanged,
            "skipped_noise": skipped_noise,
            "skipped_no_artifacts": skipped_no_artifacts,
            "repositories": ordered_briefs,
        }


async def sync_selected_repos_to_memory(
    user_id: str,
    selected_repos: list[dict[str, Any]],
    *,
    client_cls: Any = None,
    supermemory_client_cls: Any = None,
) -> dict[str, Any]:
    """
    Backend worker helper: process selected repos one by one using the Groq distiller
    model and insert their compressed summaries into per-user Supermemory.
    """
    full_names = [
        str(r.get("full_name") or r.get("name") or "").strip()
        for r in (selected_repos or [])
        if isinstance(r, dict) and (r.get("full_name") or r.get("name"))
    ]
    return await sync_user_github_repositories(
        user_id,
        include_private=True,
        include_forks=False,
        repo_full_names=full_names or None,
        client_cls=client_cls,
        supermemory_client_cls=supermemory_client_cls,
    )


async def run_background_github_sync(user_id: str) -> None:
    """Safe background wrapper invoked right after GitHub OAuth connect callback."""
    try:
        await sync_user_github_repositories(user_id)
    except Exception:
        pass
