"""
backend/app/agents/ingestion_orchestrator.py
LangGraph Ingestion & Memory Orchestrator for Profile, LinkedIn, GitHub,
Canonical Project Records, and SuperMemory Vector Index.

Pipeline (strict sequential routing):
  1. auth_and_sync_verification
  2. repository_filter_and_deduplicator
  3. project_evidence_extractor
  4. project_normalizer_and_enricher
  5. embedding_and_memory_indexer
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Literal, Optional, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import get_db
from app.core.langsmith import build_langgraph_trace_config, configure_langsmith_env, traceable
from app.services import github_sync_service
from app.services.github_oauth_service import (
    GITHUB_API_BASE,
    GitHubOAuthError,
    get_github_oauth_status,
    sanitize_repo_context_text,
)
from app.services.secrets_service import (
    has_effective_supermemory,
    use_agent_name,
    use_user_github_context,
    use_user_groq_context,
    use_user_supermemory_context,
)
from app.services.supermemory_service import upsert_repo_memory

logger = logging.getLogger(__name__)

_TOKEN_LEAK_RE = re.compile(
    r"(?i)(gh[pousr]_[A-Za-z0-9_]{12,}|github_pat_[A-Za-z0-9_]{12,}|gsk_[A-Za-z0-9]{12,}|tvly-[A-Za-z0-9-]{10,}|Bearer\s+[A-Za-z0-9._\-]{16,})"
)

_BOILERPLATE_SECTION_RE = re.compile(
    r"(?is)^#{1,3}\s*(?:installation|getting\s+started|setup|contributing|license|acknowledg(?:e)?ments?|table\s+of\s+contents)\b.*?(?=^#{1,3}\s|\Z)",
    re.MULTILINE,
)

_METRIC_RE = re.compile(
    r"(?i)\b(?:\d+(?:\.\d+)?%|\d+(?:\.\d+)?x|\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds?|rps|qps|users?|requests?|req/s|mb|gb|tb|k\+?|m\+?|hours?|mins?))\b"
)

_TECH_TAXONOMY: dict[str, str] = {
    "python": "Python",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "react": "React",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "mongodb": "MongoDB",
    "redis": "Redis",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "aws": "AWS",
    "gcp": "GCP",
    "langgraph": "LangGraph",
    "langchain": "LangChain",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "graphql": "GraphQL",
    "tailwindcss": "Tailwind CSS",
    "tailwind": "Tailwind CSS",
    "vite": "Vite",
    "pymupdf": "PyMuPDF",
    "groq": "Groq",
    "gemini": "Gemini",
    "supermemory": "SuperMemory",
    "tavily": "Tavily",
    "rust": "Rust",
    "go": "Go",
    "golang": "Go",
    "java": "Java",
    "c++": "C++",
    "sql": "SQL",
}


# ── Pydantic Data Contracts ───────────────────────────────────────────────────

class ConnectionVerificationStatus(BaseModel):
    github_connected: bool = False
    github_source: str = "none"
    github_username: str = ""
    linkedin_connected: bool = False
    linkedin_source: str = "none"
    partial_failures: list[str] = Field(default_factory=list)
    token_verified: bool = False


class RawProjectArtifact(BaseModel):
    source: Literal["github", "linkedin"]
    source_id: str
    name: str
    full_name: str = ""
    url: str = ""
    description: str = ""
    language: str = ""
    languages: dict[str, int] = Field(default_factory=dict)
    topics: list[str] = Field(default_factory=list)
    stars: int = 0
    forks_count: int = 0
    pushed_at: str = ""
    private: bool = False
    fork: bool = False
    archived: bool = False
    size: int = 0
    manifest_name: str = ""
    manifest_text: str = ""
    readme_text: str = ""
    commits_summary: list[str] = Field(default_factory=list)
    duration: str = ""
    role_title: str = ""
    bullets: list[str] = Field(default_factory=list)
    explicitly_selected: bool = False


class ExtractedProjectEvidence(BaseModel):
    source: Literal["github", "linkedin"]
    source_id: str
    name: str
    full_name: str = ""
    url: str = ""
    architecture: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    problem_solved: str = ""
    user_contributions: list[str] = Field(default_factory=list)
    raw_summary: str = ""
    date_range: str = ""
    role_title: str = ""
    private: bool = False
    stars: int = 0
    pushed_at: str = ""


class CanonicalProjectRecord(BaseModel):
    canonical_id: str
    user_id: str
    source_ids: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    name: str
    full_name: str = ""
    role_title: str = ""
    date_range: str = ""
    normalized_dates: dict[str, str] = Field(default_factory=dict)
    tech_stack: list[str] = Field(default_factory=list)
    architecture: str = ""
    problem_solved: str = ""
    impact_summary: str = ""
    evidence_bullets: list[str] = Field(default_factory=list)
    verified_metrics: list[str] = Field(default_factory=list)
    repo_url: str = ""
    stars: int = 0
    private: bool = False
    pushed_at: str = ""
    chunks: list[str] = Field(default_factory=list)
    supermemory_synced: bool = False
    updated_at: str = ""


class IngestionTelemetry(BaseModel):
    user_id: str = ""
    raw_fetched: int = 0
    filtered_kept: int = 0
    skipped_noise: int = 0
    skipped_unchanged: int = 0
    extracted_count: int = 0
    canonical_count: int = 0
    deduplicated_merged: int = 0
    supermemory_upserted: int = 0
    canonical_db_upserted: int = 0
    partial_failures: list[str] = Field(default_factory=list)
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)


class IngestionOrchestratorState(TypedDict, total=False):
    user_id: str
    repo_full_names: Optional[list[str]]
    include_private: bool
    include_forks: bool
    linkedin_import: Optional[dict[str, Any]]
    profile: dict[str, Any]
    connection_status: dict[str, Any]
    raw_artifacts: list[dict[str, Any]]
    filtered_artifacts: list[dict[str, Any]]
    skipped_unchanged_ids: list[str]
    skipped_noise_ids: list[str]
    extracted_evidence: list[dict[str, Any]]
    canonical_records: list[dict[str, Any]]
    deduplicated_merged: int
    supermemory_upserted: int
    canonical_db_upserted: int
    partial_failures: list[str]
    stage_timings_ms: dict[str, float]
    # Test/runtime hooks (never raw tokens)
    client_cls: Any
    supermemory_client_cls: Any


# ── Hygiene & Normalization Helpers ───────────────────────────────────────────

def redact_tokens(text: Any) -> str:
    """Strip any accidental OAuth/API tokens from text before storing or logging."""
    cleaned = str(text or "")
    return _TOKEN_LEAK_RE.sub("[REDACTED_TOKEN]", cleaned)


def _strip_readme_boilerplate(readme_text: str) -> str:
    """Remove badges, HTML comments, install/license boilerplate from raw READMEs."""
    text = sanitize_repo_context_text(readme_text, max_chars=8000)
    text = _BOILERPLATE_SECTION_RE.sub("", text)
    # Remove markdown image/badge lines
    lines = [
        ln
        for ln in text.splitlines()
        if not re.match(r"^\s*(?:!\[.*?\]\(.*?\)|\[!\[.*?\]\(.*?\)\]\(.*?\))\s*$", ln)
    ]
    cleaned = "\n".join(lines).strip()
    return redact_tokens(cleaned)[:4500]


def normalize_tech_token(token: str) -> str:
    raw = str(token or "").strip()
    if not raw:
        return ""
    key = raw.lower()
    return _TECH_TAXONOMY.get(key, raw)


def normalize_tech_stack(tokens: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for t in tokens:
        norm = normalize_tech_token(t)
        if not norm:
            continue
        k = norm.lower()
        if k not in seen:
            seen.add(k)
            out.append(norm)
    return out


def normalize_date_range(raw_date: str, pushed_at: str = "") -> dict[str, str]:
    raw = str(raw_date or "").strip()
    if not raw and pushed_at:
        m = re.match(r"^(\d{4}-\d{2})", pushed_at.strip())
        if m:
            return {"start": "", "end": m.group(1), "raw": m.group(1)}
    iso_matches = re.findall(r"\b(\d{4}-\d{2})(?:-\d{2})?\b", raw)
    start = iso_matches[0] if iso_matches else ""
    end = iso_matches[1] if len(iso_matches) > 1 else ("Present" if "present" in raw.lower() else "")
    return {"start": start, "end": end, "raw": raw or (pushed_at[:7] if pushed_at else "")}


def _slugify_canonical_id(source_id: str, name: str) -> str:
    base = source_id or name or "project"
    slug = re.sub(r"[^A-Za-z0-9._:-]+", "-", base.replace("/", "__")).strip("-").lower()
    return slug[:96] or "project"


def _normalize_project_key(name: str, repo_url: str = "") -> str:
    if repo_url:
        m = re.search(r"github\.com/([^/]+/[^/?#]+)", repo_url, re.IGNORECASE)
        if m:
            return m.group(1).strip().rstrip("/").lower()
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _sanitize_ingestion_io(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _sanitize_ingestion_io(v)
            for k, v in value.items()
            if k not in {"token", "access_token", "client_cls", "supermemory_client_cls"}
        }
    if isinstance(value, list):
        return [_sanitize_ingestion_io(v) for v in value]
    if isinstance(value, str):
        return redact_tokens(value)
    return value


def _extract_grounded_metrics(texts: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for text in texts:
        for m in _METRIC_RE.finditer(str(text or "")):
            val = m.group(0).strip()
            if val.lower() not in seen:
                seen.add(val.lower())
                found.append(val)
    return found[:8]


async def _persist_raw_artifacts(user_id: str, artifacts: list[RawProjectArtifact]) -> None:
    if not artifacts:
        return
    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    coll = db.raw_repo_artifacts
    for art in artifacts:
        doc = art.model_dump()
        doc["user_id"] = user_id
        doc["readme_text"] = redact_tokens(doc.get("readme_text", ""))[:6000]
        doc["manifest_text"] = redact_tokens(doc.get("manifest_text", ""))[:4000]
        doc["updated_at"] = now
        await coll.update_one(
            {"user_id": user_id, "source_id": art.source_id},
            {"$set": doc},
            upsert=True,
        )


def _extract_linkedin_artifacts(
    profile: dict[str, Any],
    linkedin_import: Optional[dict[str, Any]],
) -> tuple[list[RawProjectArtifact], list[str]]:
    """Extract approved LinkedIn / imported profile project & experience artifacts cleanly."""
    partial_failures: list[str] = []
    artifacts: list[RawProjectArtifact] = []
    payload = linkedin_import if isinstance(linkedin_import, dict) else {}

    if payload.get("error"):
        partial_failures.append(f"linkedin_import: {redact_tokens(payload['error'])}")
        return artifacts, partial_failures

    raw_projects = payload.get("projects")
    if raw_projects is None:
        raw_projects = profile.get("projects") or []

    for idx, proj in enumerate(raw_projects if isinstance(raw_projects, list) else []):
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or proj.get("title") or "").strip()
        if not name:
            continue
        link = str(proj.get("link") or proj.get("url") or "").strip()
        tech_raw = proj.get("tech_stack") or proj.get("technologies") or []
        if isinstance(tech_raw, str):
            topics = [t.strip() for t in re.split(r"[,;/|]+", tech_raw) if t.strip()]
        elif isinstance(tech_raw, list):
            topics = [str(t).strip() for t in tech_raw if str(t).strip()]
        else:
            topics = []
        bullets = [str(b).strip() for b in (proj.get("bullets") or []) if str(b).strip()]
        desc = redact_tokens(str(proj.get("description") or "").strip())
        artifacts.append(
            RawProjectArtifact(
                source="linkedin",
                source_id=f"linkedin:project:{idx}:{re.sub(r'[^a-zA-Z0-9_-]+', '-', name.lower())[:40]}",
                name=name,
                url=link,
                description=desc,
                topics=topics,
                bullets=bullets,
                duration=str(proj.get("duration") or ""),
                role_title=str(proj.get("role") or "Project Contributor"),
                explicitly_selected=True,
            )
        )
    return artifacts, partial_failures


# ── Node 1: Auth & Sync Verification ──────────────────────────────────────────

@traceable(
    name="ingestion_auth_and_sync_verification",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def _auth_and_sync_verification_node(state: IngestionOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    user_id = state["user_id"]
    profile = dict(state.get("profile") or await db.profiles.find_one({"user_id": user_id}) or {})
    profile.pop("_id", None)

    partial_failures: list[str] = list(state.get("partial_failures") or [])
    raw_artifacts: list[RawProjectArtifact] = []

    oauth_status = await get_github_oauth_status(user_id)
    profile_username = str(profile.get("github_username") or "").strip()
    if not profile_username and isinstance(profile.get("github"), str) and "github.com/" in profile["github"]:
        profile_username = profile["github"].split("github.com/", 1)[1].split("/", 1)[0].strip().removeprefix("@")

    github_connected = bool(oauth_status.get("connected") or profile_username)
    github_source = "oauth" if oauth_status.get("connected") else ("public_username" if profile_username else "none")

    # LinkedIn / Approved Import ingestion (partial-failure tolerant)
    linkedin_import = state.get("linkedin_import")
    linkedin_connected = bool(linkedin_import or profile.get("linkedin") or profile.get("linkedin_username"))
    li_artifacts, li_failures = _extract_linkedin_artifacts(profile, linkedin_import)
    raw_artifacts.extend(li_artifacts)
    partial_failures.extend(li_failures)

    # GitHub OAuth & REST API ingestion inside transient Encrypted Token Vault context
    repo_filter = state.get("repo_full_names")
    selected_filter = (
        {str(n).strip().lower() for n in repo_filter if isinstance(n, str) and n.strip()}
        if repo_filter
        else None
    )
    include_private = bool(state.get("include_private", True))
    client_cls = state.get("client_cls")

    token_verified = False
    async with use_user_github_context(user_id) as gh_ctx:
        token = str(getattr(gh_ctx, "access_token", None) or "").strip()
        if token:
            token_verified = True
        if gh_ctx.source == "user_oauth" or profile_username:
            effective_client = client_cls or httpx.AsyncClient
            headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            repos_endpoint = (
                f"{GITHUB_API_BASE}/user/repos"
                if gh_ctx.source == "user_oauth" or not profile_username
                else f"{GITHUB_API_BASE}/users/{profile_username}/repos"
            )
            try:
                async with effective_client(timeout=20.0, headers=headers) as client:
                    discovered: list[dict[str, Any]] = []
                    for page in range(1, 5):
                        resp = await client.get(
                            repos_endpoint,
                            params={"type": "owner", "sort": "pushed", "per_page": 100, "page": page},
                        )
                        if resp.status_code >= 400:
                            partial_failures.append(f"github_api: status {resp.status_code}")
                            break
                        items = resp.json()
                        if not isinstance(items, list):
                            partial_failures.append("github_api: invalid response")
                            break
                        discovered.extend(r for r in items if isinstance(r, dict))
                        if len(items) < 100:
                            break

                    for repo in discovered:
                        full_name = str(repo.get("full_name") or "").strip()
                        if not full_name:
                            continue
                        is_explicit = selected_filter is not None and full_name.lower() in selected_filter
                        if selected_filter is not None and not is_explicit:
                            continue
                        if not include_private and repo.get("private"):
                            continue

                        languages, manifest_name, manifest_text, _has_m, readme_text, _has_r = (
                            await github_sync_service._fetch_repo_artifacts(client, full_name)
                        )
                        raw_artifacts.append(
                            RawProjectArtifact(
                                source="github",
                                source_id=f"github:{full_name}",
                                name=str(repo.get("name") or full_name.split("/")[-1]),
                                full_name=full_name,
                                url=str(repo.get("html_url") or ""),
                                description=redact_tokens(repo.get("description") or ""),
                                language=str(repo.get("language") or ""),
                                languages=languages if isinstance(languages, dict) else {},
                                topics=[str(t).strip() for t in (repo.get("topics") or []) if str(t).strip()],
                                stars=int(repo.get("stargazers_count") or 0),
                                forks_count=int(repo.get("forks_count") or 0),
                                pushed_at=str(repo.get("pushed_at") or ""),
                                private=bool(repo.get("private", False)),
                                fork=bool(repo.get("fork", False)),
                                archived=bool(repo.get("archived", False)),
                                size=int(repo.get("size") or 0),
                                manifest_name=manifest_name,
                                manifest_text=redact_tokens(manifest_text),
                                readme_text=redact_tokens(readme_text),
                                explicitly_selected=is_explicit,
                            )
                        )
            except Exception as exc:
                partial_failures.append(f"github_sync: {redact_tokens(exc)}")
        else:
            partial_failures.append("github_unlinked: no OAuth token or github_username")

    await _persist_raw_artifacts(user_id, raw_artifacts)

    # Record connection verification status in Profile DB without storing any credentials
    conn_status = ConnectionVerificationStatus(
        github_connected=github_connected,
        github_source=github_source,
        github_username=profile_username,
        linkedin_connected=linkedin_connected,
        linkedin_source="import" if linkedin_import else ("profile" if profile.get("linkedin") else "none"),
        partial_failures=partial_failures,
        token_verified=token_verified,
    ).model_dump()

    await db.profiles.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "connection_sync_status": conn_status,
                "updated_at": datetime.now(timezone.utc).replace(tzinfo=None),
            }
        },
        upsert=True,
    )

    timings = dict(state.get("stage_timings_ms") or {})
    timings["auth_and_sync_verification"] = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "profile": profile,
        "connection_status": conn_status,
        "raw_artifacts": [art.model_dump() for art in raw_artifacts],
        "partial_failures": partial_failures,
        "stage_timings_ms": timings,
    }


# ── Node 2: Repository Filter and Deduplicator ────────────────────────────────

@traceable(
    name="ingestion_repository_filter_and_deduplicator",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def _repository_filter_and_deduplicator_node(state: IngestionOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    profile = state.get("profile") or {}
    sync_state = profile.get("github_sync_state") or {}
    include_forks = bool(state.get("include_forks", False))
    user_id = state["user_id"]
    db = get_db()

    filtered: list[dict[str, Any]] = []
    skipped_noise: list[str] = []
    skipped_unchanged: list[str] = []
    seen_source_ids: set[str] = set()

    for raw in state.get("raw_artifacts") or []:
        if not isinstance(raw, dict):
            continue
        source_id = str(raw.get("source_id") or "")
        if not source_id or source_id in seen_source_ids:
            continue
        seen_source_ids.add(source_id)

        if raw.get("source") == "github":
            explicit = bool(raw.get("explicitly_selected"))
            if not explicit and (
                raw.get("archived")
                or (raw.get("fork") and not include_forks)
                or int(raw.get("size") or 0) == 0
            ):
                skipped_noise.append(source_id)
                continue

            full_name = str(raw.get("full_name") or "")
            pushed_at = str(raw.get("pushed_at") or "").strip()
            prev = sync_state.get(full_name) if isinstance(sync_state, dict) else None
            canonical_exists = await db.canonical_projects.find_one(
                {"user_id": user_id, "canonical_id": _slugify_canonical_id(source_id, raw.get("name", ""))}
            )
            if (
                not explicit
                and isinstance(prev, dict)
                and pushed_at
                and prev.get("pushed_at") == pushed_at
                and prev.get("supermemory_synced")
                and canonical_exists is not None
            ):
                skipped_unchanged.append(source_id)
                continue

            cleaned = dict(raw)
            cleaned["readme_text"] = _strip_readme_boilerplate(str(raw.get("readme_text") or ""))
            filtered.append(cleaned)
        else:
            filtered.append(dict(raw))

    timings = dict(state.get("stage_timings_ms") or {})
    timings["repository_filter_and_deduplicator"] = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "filtered_artifacts": filtered,
        "skipped_noise_ids": skipped_noise,
        "skipped_unchanged_ids": skipped_unchanged,
        "stage_timings_ms": timings,
    }


# ── Node 3: Project Evidence Extractor ────────────────────────────────────────

@traceable(
    name="ingestion_project_evidence_extractor",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def _project_evidence_extractor_node(state: IngestionOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    user_id = state["user_id"]
    extracted: list[dict[str, Any]] = []

    async with use_user_groq_context(user_id):
        for raw in state.get("filtered_artifacts") or []:
            source = raw.get("source", "github")
            if source == "github":
                repo_meta = {
                    "name": raw.get("name", ""),
                    "full_name": raw.get("full_name", ""),
                    "description": raw.get("description", ""),
                    "language": raw.get("language", ""),
                    "topics": raw.get("topics", []),
                    "stargazers_count": raw.get("stars", 0),
                    "forks_count": raw.get("forks_count", 0),
                    "pushed_at": raw.get("pushed_at", ""),
                    "html_url": raw.get("url", ""),
                    "private": bool(raw.get("private", False)),
                }
                lang_keys = list((raw.get("languages") or {}).keys())
                with use_agent_name("project_evidence_extractor"):
                    summary, distilled_topics = await github_sync_service.distill_repo_brief_with_groq(
                        user_id=user_id,
                        repo=repo_meta,
                        languages=lang_keys,
                        manifest_name=str(raw.get("manifest_name") or ""),
                        manifest_text=str(raw.get("manifest_text") or ""),
                        readme_text=str(raw.get("readme_text") or ""),
                    )
                extra_topics = list(distilled_topics) if isinstance(distilled_topics, (list, tuple)) else []
                stack = [raw.get("language", "")] + lang_keys + list(raw.get("topics") or []) + extra_topics
                metrics = _extract_grounded_metrics(
                    [summary, str(raw.get("description") or ""), str(raw.get("readme_text") or "")]
                )
                problem_solved = str(raw.get("description") or summary.split(".")[0]).strip()
                contribs = [
                    line.strip("-* ").strip()
                    for line in str(summary).splitlines()
                    if line.strip()
                ]
                if len(contribs) <= 1 and summary:
                    contribs = [s.strip() for s in re.split(r"(?<=[.!?])\s+", summary) if len(s.strip()) > 12][:4]
                ev = ExtractedProjectEvidence(
                    source="github",
                    source_id=str(raw.get("source_id") or ""),
                    name=str(raw.get("name") or ""),
                    full_name=str(raw.get("full_name") or ""),
                    url=str(raw.get("url") or ""),
                    architecture=redact_tokens(summary),
                    tech_stack=normalize_tech_stack(stack),
                    metrics=metrics,
                    problem_solved=redact_tokens(problem_solved),
                    user_contributions=[redact_tokens(c) for c in contribs[:5]],
                    raw_summary=redact_tokens(summary),
                    date_range=str(raw.get("pushed_at") or "")[:7],
                    role_title="Repository Author & Engineer",
                    private=bool(raw.get("private", False)),
                    stars=int(raw.get("stars") or 0),
                    pushed_at=str(raw.get("pushed_at") or ""),
                )
            else:
                bullets = [redact_tokens(b) for b in (raw.get("bullets") or []) if str(b).strip()]
                desc = redact_tokens(raw.get("description") or "")
                metrics = _extract_grounded_metrics(bullets + [desc])
                ev = ExtractedProjectEvidence(
                    source="linkedin",
                    source_id=str(raw.get("source_id") or ""),
                    name=str(raw.get("name") or ""),
                    url=str(raw.get("url") or ""),
                    architecture=desc or (bullets[0] if bullets else ""),
                    tech_stack=normalize_tech_stack(list(raw.get("topics") or [])),
                    metrics=metrics,
                    problem_solved=desc or (bullets[0] if bullets else ""),
                    user_contributions=bullets[:5],
                    raw_summary=desc or "; ".join(bullets[:2]),
                    date_range=str(raw.get("duration") or ""),
                    role_title=str(raw.get("role_title") or "Contributor"),
                )
            extracted.append(ev.model_dump())

    timings = dict(state.get("stage_timings_ms") or {})
    timings["project_evidence_extractor"] = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "extracted_evidence": extracted,
        "stage_timings_ms": timings,
    }


# ── Node 4: Project Normalizer and Enricher ───────────────────────────────────

@traceable(
    name="ingestion_project_normalizer_and_enricher",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def _project_normalizer_and_enricher_node(state: IngestionOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    user_id = state["user_id"]
    now_iso = datetime.now(timezone.utc).isoformat()
    merged_by_key: dict[str, CanonicalProjectRecord] = {}
    deduplicated_merged = 0

    for item in state.get("extracted_evidence") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        url = str(item.get("url") or "").strip()
        dedup_key = _normalize_project_key(name, url)
        tech_stack = normalize_tech_stack(list(item.get("tech_stack") or []))
        dates = normalize_date_range(str(item.get("date_range") or ""), str(item.get("pushed_at") or ""))
        source_id = str(item.get("source_id") or "")
        source = str(item.get("source") or "github")
        contribs = [redact_tokens(c) for c in (item.get("user_contributions") or []) if str(c).strip()]
        metrics = [redact_tokens(m) for m in (item.get("metrics") or []) if str(m).strip()]
        impact_summary = redact_tokens(item.get("raw_summary") or item.get("architecture") or "").strip()

        existing = merged_by_key.get(dedup_key)
        if existing is not None:
            deduplicated_merged += 1
            if source_id and source_id not in existing.source_ids:
                existing.source_ids.append(source_id)
            if source and source not in existing.sources:
                existing.sources.append(source)
            existing.tech_stack = normalize_tech_stack(existing.tech_stack + tech_stack)
            for b in contribs:
                if b not in existing.evidence_bullets:
                    existing.evidence_bullets.append(b)
            for m in metrics:
                if m not in existing.verified_metrics:
                    existing.verified_metrics.append(m)
            if not existing.repo_url and url:
                existing.repo_url = url
            if len(impact_summary) > len(existing.impact_summary):
                existing.impact_summary = impact_summary
            if dates.get("raw") and not existing.date_range:
                existing.date_range = dates["raw"]
                existing.normalized_dates = dates
            continue

        canonical_id = _slugify_canonical_id(source_id, name)
        chunks = [
            f"Project: {name}",
            f"Stack: {', '.join(tech_stack)}" if tech_stack else "",
            f"Summary: {impact_summary}" if impact_summary else "",
            *[f"Evidence: {b}" for b in contribs[:4]],
            f"Metrics: {', '.join(metrics)}" if metrics else "",
        ]
        merged_by_key[dedup_key] = CanonicalProjectRecord(
            canonical_id=canonical_id,
            user_id=user_id,
            source_ids=[source_id] if source_id else [],
            sources=[source] if source else [],
            name=name,
            full_name=str(item.get("full_name") or ""),
            role_title=str(item.get("role_title") or "Engineer"),
            date_range=dates.get("raw") or "",
            normalized_dates=dates,
            tech_stack=tech_stack,
            architecture=redact_tokens(item.get("architecture") or ""),
            problem_solved=redact_tokens(item.get("problem_solved") or ""),
            impact_summary=impact_summary,
            evidence_bullets=contribs[:6],
            verified_metrics=metrics,
            repo_url=url,
            stars=int(item.get("stars") or 0),
            private=bool(item.get("private", False)),
            pushed_at=str(item.get("pushed_at") or ""),
            chunks=[c for c in chunks if c],
            updated_at=now_iso,
        )

    canonical_list = [rec.model_dump() for rec in merged_by_key.values()]
    timings = dict(state.get("stage_timings_ms") or {})
    timings["project_normalizer_and_enricher"] = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "canonical_records": canonical_list,
        "deduplicated_merged": deduplicated_merged,
        "stage_timings_ms": timings,
    }


# ── Node 5: Embedding and Memory Indexer (Dual-Write) ─────────────────────────

@traceable(
    name="ingestion_embedding_and_memory_indexer",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def _embedding_and_memory_indexer_node(state: IngestionOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    user_id = state["user_id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = datetime.now(timezone.utc).isoformat()
    sm_client_cls = state.get("supermemory_client_cls")

    sm_upserted = 0
    canonical_db_upserted = 0
    updated_records: list[dict[str, Any]] = []
    sync_state_updates: dict[str, Any] = {}

    async with use_user_supermemory_context(user_id):
        can_use_sm = has_effective_supermemory()
        for rec_dict in state.get("canonical_records") or []:
            rec = CanonicalProjectRecord(**rec_dict)
            chunk_text = "\n".join(rec.chunks)
            repo_payload = {
                "name": rec.name,
                "full_name": rec.full_name or rec.name,
                "url": rec.repo_url,
                "html_url": rec.repo_url,
                "language": rec.tech_stack[0] if rec.tech_stack else "",
                "topics": rec.tech_stack[1:8],
                "stars": rec.stars,
                "pushed_at": rec.pushed_at,
                "private": rec.private,
                "description": rec.problem_solved or rec.impact_summary,
                "context_summary": rec.impact_summary,
                "canonical_id": rec.canonical_id,
                "sources": rec.sources,
            }

            synced_sm = False
            if can_use_sm:
                synced_sm = await upsert_repo_memory(
                    user_id,
                    repo_payload,
                    redact_tokens(chunk_text),
                    client_cls=sm_client_cls,
                )
                if synced_sm:
                    sm_upserted += 1

            rec.supermemory_synced = bool(synced_sm)
            rec.updated_at = now_iso
            doc = rec.model_dump()

            # Dual-Write 1: Canonical Project Records collection (idempotent by user_id + canonical_id)
            res = await db.canonical_projects.update_one(
                {"user_id": user_id, "canonical_id": rec.canonical_id},
                {"$set": {**doc, "updated_at_dt": now}},
                upsert=True,
            )
            if getattr(res, "acknowledged", True):
                canonical_db_upserted += 1

            if rec.full_name:
                sync_state_updates[rec.full_name] = {
                    "pushed_at": rec.pushed_at,
                    "synced_at": now_iso,
                    "private": rec.private,
                    "canonical_id": rec.canonical_id,
                    "supermemory_synced": rec.supermemory_synced,
                }
            updated_records.append(doc)

    # Update profile telemetry & sync state cleanly
    profile_doc = await db.profiles.find_one({"user_id": user_id}) or {}
    merged_sync_state = dict(profile_doc.get("github_sync_state") or {})
    merged_sync_state.update(sync_state_updates)
    await db.profiles.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "github_sync_state": merged_sync_state,
                "last_ingestion_at": now_iso,
                "canonical_project_count": await db.canonical_projects.count_documents({"user_id": user_id}),
                "updated_at": now,
            }
        },
        upsert=True,
    )

    timings = dict(state.get("stage_timings_ms") or {})
    timings["embedding_and_memory_indexer"] = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "canonical_records": updated_records,
        "supermemory_upserted": sm_upserted,
        "canonical_db_upserted": canonical_db_upserted,
        "stage_timings_ms": timings,
    }


def build_ingestion_orchestrator_graph():
    """Compile the strict sequential LangGraph workflow for profile & memory ingestion."""
    workflow = StateGraph(IngestionOrchestratorState)
    workflow.add_node("auth_and_sync_verification", _auth_and_sync_verification_node)
    workflow.add_node("repository_filter_and_deduplicator", _repository_filter_and_deduplicator_node)
    workflow.add_node("project_evidence_extractor", _project_evidence_extractor_node)
    workflow.add_node("project_normalizer_and_enricher", _project_normalizer_and_enricher_node)
    workflow.add_node("embedding_and_memory_indexer", _embedding_and_memory_indexer_node)

    workflow.add_edge(START, "auth_and_sync_verification")
    workflow.add_edge("auth_and_sync_verification", "repository_filter_and_deduplicator")
    workflow.add_edge("repository_filter_and_deduplicator", "project_evidence_extractor")
    workflow.add_edge("project_evidence_extractor", "project_normalizer_and_enricher")
    workflow.add_edge("project_normalizer_and_enricher", "embedding_and_memory_indexer")
    workflow.add_edge("embedding_and_memory_indexer", END)
    return workflow.compile()


_ingestion_graph = build_ingestion_orchestrator_graph()


async def save_canonical_projects_for_user(
    user_id: str,
    repos: list[dict[str, Any]],
    *,
    supermemory_synced: bool = False,
) -> int:
    """Shared idempotent helper so legacy sync paths also populate Canonical Project Records."""
    if not repos:
        return 0
    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = datetime.now(timezone.utc).isoformat()
    saved = 0
    for repo in repos:
        if not isinstance(repo, dict):
            continue
        full_name = str(repo.get("full_name") or "").strip()
        name = str(repo.get("name") or full_name.split("/")[-1] or "").strip()
        if not name:
            continue
        source_id = f"github:{full_name}" if full_name else f"github:{name}"
        canonical_id = _slugify_canonical_id(source_id, name)
        summary = redact_tokens(
            repo.get("context_summary") or repo.get("summary") or repo.get("description") or ""
        ).strip()
        tech_stack = normalize_tech_stack(
            [str(repo.get("language") or "")] + list(repo.get("topics") or []) + list(repo.get("languages") or [])
        )
        rec = CanonicalProjectRecord(
            canonical_id=canonical_id,
            user_id=user_id,
            source_ids=[source_id],
            sources=["github"],
            name=name,
            full_name=full_name,
            role_title="Repository Author & Engineer",
            date_range=str(repo.get("pushed_at") or "")[:7],
            normalized_dates=normalize_date_range("", str(repo.get("pushed_at") or "")),
            tech_stack=tech_stack,
            architecture=summary,
            problem_solved=redact_tokens(repo.get("description") or summary),
            impact_summary=summary,
            evidence_bullets=[s.strip() for s in re.split(r"(?<=[.!?])\s+", summary) if len(s.strip()) > 10][:4],
            verified_metrics=_extract_grounded_metrics([summary, str(repo.get("description") or "")]),
            repo_url=str(repo.get("url") or repo.get("html_url") or ""),
            stars=int(repo.get("stars") or repo.get("stargazers_count") or 0),
            private=bool(repo.get("private", False)),
            pushed_at=str(repo.get("pushed_at") or ""),
            chunks=[line for line in [f"Project: {name}", f"Stack: {', '.join(tech_stack)}" if tech_stack else "", summary] if line],
            supermemory_synced=bool(repo.get("supermemory_synced", supermemory_synced)),
            updated_at=now_iso,
        )
        res = await db.canonical_projects.update_one(
            {"user_id": user_id, "canonical_id": canonical_id},
            {"$set": {**rec.model_dump(), "updated_at_dt": now}},
            upsert=True,
        )
        if getattr(res, "acknowledged", True):
            saved += 1
    return saved


@traceable(
    name="run_ingestion_orchestrator",
    run_type="chain",
    process_inputs=_sanitize_ingestion_io,
    process_outputs=_sanitize_ingestion_io,
)
async def run_ingestion_orchestrator(
    user_id: str,
    *,
    repo_full_names: Optional[list[str]] = None,
    include_private: bool = True,
    include_forks: bool = False,
    linkedin_import: Optional[dict[str, Any]] = None,
    profile: Optional[dict[str, Any]] = None,
    client_cls: Any = None,
    supermemory_client_cls: Any = None,
) -> dict[str, Any]:
    """Execute the full Ingestion & Memory Orchestrator LangGraph."""
    initial_state: IngestionOrchestratorState = {
        "user_id": user_id,
        "repo_full_names": repo_full_names,
        "include_private": include_private,
        "include_forks": include_forks,
        "linkedin_import": linkedin_import,
        "partial_failures": [],
        "stage_timings_ms": {},
        "client_cls": client_cls,
        "supermemory_client_cls": supermemory_client_cls,
    }
    if profile is not None:
        initial_state["profile"] = dict(profile)

    configure_langsmith_env()
    config = build_langgraph_trace_config(
        run_name="Ingestion & Memory Orchestrator",
        user_id=user_id,
        tags=["orchestrator:ingestion"],
    )
    final_state = await _ingestion_graph.ainvoke(initial_state, config=config)

    telemetry = IngestionTelemetry(
        user_id=user_id,
        raw_fetched=len(final_state.get("raw_artifacts") or []),
        filtered_kept=len(final_state.get("filtered_artifacts") or []),
        skipped_noise=len(final_state.get("skipped_noise_ids") or []),
        skipped_unchanged=len(final_state.get("skipped_unchanged_ids") or []),
        extracted_count=len(final_state.get("extracted_evidence") or []),
        canonical_count=len(final_state.get("canonical_records") or []),
        deduplicated_merged=int(final_state.get("deduplicated_merged") or 0),
        supermemory_upserted=int(final_state.get("supermemory_upserted") or 0),
        canonical_db_upserted=int(final_state.get("canonical_db_upserted") or 0),
        partial_failures=list(final_state.get("partial_failures") or []),
        stage_timings_ms=dict(final_state.get("stage_timings_ms") or {}),
    )
    return {
        "connection_status": final_state.get("connection_status") or {},
        "canonical_records": final_state.get("canonical_records") or [],
        "telemetry": telemetry.model_dump(),
    }
