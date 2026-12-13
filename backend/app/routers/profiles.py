"""
backend/app/routers/profiles.py
Profile CRUD + PDF resume upload/parse endpoints.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.profile import ProfileUpdateRequest, UserProfile
from app.services.github_oauth_service import GitHubOAuthError
from app.agents.ingestion_orchestrator import run_ingestion_orchestrator
from app.services.github_sync_service import (
    run_background_github_sync,
    sync_user_github_repositories,
)
from app.services.linkedin_scraper_service import (
    LinkedInScraperError,
    is_linkedin_scraper_configured,
    merge_linkedin_data_into_profile,
    scrape_linkedin_profile_for_resume,
)
from app.services.resume_parser_service import (
    extract_pdf_text_and_links,
    parse_resume_text_to_profile,
    parse_resume_text_to_profile_ai,
)
from app.services.secrets_service import use_user_groq_context

router   = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])

_GITHUB_USERNAME_PATTERN = r"^(?:[A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9-]{0,37}[A-Za-z0-9])$"


class GitHubReposRequest(BaseModel):
    github_username: str = Field(..., min_length=1, max_length=39, pattern=_GITHUB_USERNAME_PATTERN)


class GitHubSyncRequest(BaseModel):
    include_private: bool = True
    include_forks: bool = False
    repo_full_names: Optional[list[str]] = None


class ProfileIngestRequest(BaseModel):
    include_private: bool = True
    include_forks: bool = False
    repo_full_names: Optional[list[str]] = None
    linkedin_import: Optional[dict] = None


class LinkedInScrapeRequest(BaseModel):
    linkedin_url: str = Field(..., min_length=10, max_length=500)
    apply: bool = True
    merge: bool = True
    force_refresh: bool = False


@router.get("/me")
async def get_my_profile(current_user: dict = Depends(get_current_user)):
    db = get_db()
    profile = await db.profiles.find_one({"user_id": current_user["sub"]})
    if not profile:
        # Create empty profile on first access
        empty = UserProfile(user_id=current_user["sub"]).model_dump()
        await db.profiles.insert_one(empty)
        profile = empty

    profile.pop("_id", None)
    return profile


@router.post("/github/repos")
async def get_github_repositories(
    body: GitHubReposRequest,
    _current_user: dict = Depends(get_current_user),
):
    """Fetch public repositories for a GitHub username."""
    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"Accept": "application/vnd.github+json"},
        ) as client:
            response = await client.get(
                f"https://api.github.com/users/{body.github_username}/repos",
                params={"sort": "pushed", "per_page": 100, "type": "owner"},
            )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Could not reach GitHub. Please try again.") from exc

    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="GitHub username not found.")
    if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
        raise HTTPException(status_code=429, detail="GitHub API rate limit reached. Please try again later.")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="GitHub could not return repositories. Please try again.")

    try:
        repositories = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="GitHub returned an invalid repository response.") from exc
    if not isinstance(repositories, list):
        raise HTTPException(status_code=502, detail="GitHub returned an unexpected repository response.")

    return {
        "repositories": [
            {
                "name": repo.get("name", ""),
                "description": repo.get("description") or "",
                "url": repo.get("html_url", ""),
                "language": repo.get("language") or "",
                "topics": repo.get("topics") or [],
                "stars": repo.get("stargazers_count", 0),
                "fork": repo.get("fork", False),
            }
            for repo in repositories
            if isinstance(repo, dict)
        ]
    }


@router.post("/github/sync")
async def sync_github_repositories(
    body: Optional[GitHubSyncRequest] = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    """
    Sync all user-owned GitHub repositories (with noise gate, pushed_at delta check,
    Groq technical brief distillation, MongoDB profile cache, and Supermemory upsert).
    """
    req = body or GitHubSyncRequest()
    try:
        return await sync_user_github_repositories(
            current_user["sub"],
            include_private=req.include_private,
            include_forks=req.include_forks,
            repo_full_names=req.repo_full_names,
        )
    except GitHubOAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post("/ingest")
async def ingest_profile_and_projects(
    body: Optional[ProfileIngestRequest] = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    """Run the Ingestion & Memory Orchestrator (LinkedIn + GitHub -> Canonical DB + SuperMemory)."""
    req = body or ProfileIngestRequest()
    return await run_ingestion_orchestrator(
        current_user["sub"],
        repo_full_names=req.repo_full_names,
        include_private=req.include_private,
        include_forks=req.include_forks,
        linkedin_import=req.linkedin_import,
    )


@router.get("/linkedin/status")
async def get_linkedin_connection_status(current_user: dict = Depends(get_current_user)):
    """Return whether LinkedIn scraping is configured and the user's sync state."""
    db = get_db()
    profile = await db.profiles.find_one({"user_id": current_user["sub"]}) or {}
    linkedin_url = (profile.get("linkedin") or "").strip()
    linkedin_username = (profile.get("linkedin_username") or "").strip()
    synced_at = profile.get("linkedin_synced_at")
    return {
        "configured": is_linkedin_scraper_configured(),
        "connected": bool(synced_at and (linkedin_url or linkedin_username)),
        "linkedin": linkedin_url,
        "linkedin_username": linkedin_username,
        "synced_at": synced_at,
        "import_counts": profile.get("linkedin_import_counts") or {},
    }


@router.post("/linkedin/scrape")
async def scrape_and_import_linkedin_profile(
    body: LinkedInScrapeRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Scrape a single LinkedIn profile URL using `linkedin_scraper`, extract only
    resume-relevant fields, and optionally merge/save them into the user's profile.
    """
    try:
        normalized_url, imported, cached, scraped_at = await scrape_linkedin_profile_for_resume(
            body.linkedin_url,
            force_refresh=body.force_refresh,
        )
    except LinkedInScraperError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    db = get_db()
    existing = await db.profiles.find_one({"user_id": current_user["sub"]})
    merged_update, counts = merge_linkedin_data_into_profile(
        existing, imported, merge=body.merge
    )

    saved_profile = None
    if body.apply:
        profile_update = {
            **merged_update,
            "user_id": current_user["sub"],
            "linkedin_synced_at": scraped_at,
            "linkedin_import_counts": counts,
            "updated_at": datetime.utcnow(),
        }
        result = await db.profiles.update_one(
            {"user_id": current_user["sub"]},
            {"$set": profile_update},
            upsert=True,
        )
        if not result.acknowledged:
            raise HTTPException(status_code=500, detail="Failed to save LinkedIn profile data.")
        saved_profile = await db.profiles.find_one({"user_id": current_user["sub"]})
        if saved_profile:
            saved_profile.pop("_id", None)

    return {
        "status": "success",
        "cached": cached,
        "applied": body.apply,
        "linkedin_url": normalized_url,
        "linkedin_username": imported["linkedin_username"],
        "synced_at": scraped_at,
        "counts": counts,
        "imported": imported,
        "profile": saved_profile,
    }


@router.delete("/linkedin/connection")
async def disconnect_linkedin_sync(current_user: dict = Depends(get_current_user)):
    """Clear LinkedIn sync status without deleting edited resume sections."""
    db = get_db()
    await db.profiles.update_one(
        {"user_id": current_user["sub"]},
        {
            "$set": {
                "linkedin_synced_at": None,
                "linkedin_import_counts": {},
                "updated_at": datetime.utcnow(),
            }
        },
    )
    return {"disconnected": True, "message": "LinkedIn connection cleared."}

@router.put("/me")
async def update_my_profile(
    body: ProfileUpdateRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    db = get_db()
    update_data = {
        k: v.model_dump() if hasattr(v, "model_dump") else
           ([item.model_dump() if hasattr(item, "model_dump") else item for item in v] if isinstance(v, list) else v)
        for k, v in body.model_dump(exclude_none=True).items()
    }
    if update_data.get("github") and not update_data.get("github_username"):
        raw_gh = str(update_data["github"]).strip().rstrip("/")
        if "github.com/" in raw_gh:
            update_data["github_username"] = raw_gh.split("github.com/", 1)[1].split("/", 1)[0].removeprefix("@")
    if update_data.get("linkedin") and not update_data.get("linkedin_username"):
        raw_li = str(update_data["linkedin"]).strip().rstrip("/")
        if "linkedin.com/in/" in raw_li:
            update_data["linkedin_username"] = raw_li.split("linkedin.com/in/", 1)[1].split("/", 1)[0].removeprefix("@")

    update_data["user_id"] = current_user["sub"]
    update_data["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None)

    result = await db.profiles.update_one(
        {"user_id": current_user["sub"]},
        {"$set": update_data},
        upsert=True,
    )
    if not result.acknowledged:
        raise HTTPException(status_code=500, detail="Failed to save profile.")

    profile = await db.profiles.find_one({"user_id": current_user["sub"]})
    profile.pop("_id", None)

    touched_social = any(
        k in update_data
        for k in ("github", "github_username", "linkedin", "linkedin_username")
    )
    has_github_ref = bool(
        (profile.get("github_username") or "").strip()
        or (profile.get("github") or "").strip()
    )
    if touched_social and has_github_ref:
        background_tasks.add_task(run_background_github_sync, current_user["sub"])

    return profile


# ── POST /profiles/parse-resume ───────────────────────────────────────────────

@router.post("/parse-resume")
async def parse_resume_upload(
    file: UploadFile = File(...),
    apply: bool = Query(default=False, description="Persist extracted fields directly into the user's profile."),
    use_groq: bool = Query(
        default=False,
        description="Use the Groq LLM agent (requires GROQ_API_KEY) to structure the parsed data; deterministic parser is used otherwise / on failure.",
    ),
    current_user: dict = Depends(get_current_user),
):
    """
    Upload a PDF or plain-text resume.
    Extracts text & hyperlinks with PyMuPDF (pdfplumber fallback) and maps
    fields to the user's profile structure.

    When ``use_groq=true`` and ``GROQ_API_KEY`` is configured, a small Groq
    agent (model ``meta-llama/llama-prompt-guard-2-86m`` by default) structures
    the parsed data, always falling back to the deterministic Python parser on
    any error. When ``apply=true``, immediately updates the saved profile.
    """
    allowed = {"application/pdf", "text/plain"}
    fname = (file.filename or "").lower()
    ct = file.content_type or ""
    if ct not in allowed and not fname.endswith((".pdf", ".txt")):
        raise HTTPException(
            status_code=400,
            detail="Only PDF or plain-text (.txt) files are supported.",
        )

    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:  # 5 MB limit
        raise HTTPException(status_code=400, detail="File too large (max 5 MB).")

    links: list[str] = []
    if fname.endswith(".pdf") or ct == "application/pdf":
        text, links = extract_pdf_text_and_links(raw)
    else:
        text = raw.decode("utf-8", errors="ignore")

    text = text.strip()
    if len(text) < 50:
        raise HTTPException(
            status_code=422,
            detail="Could not extract readable text from the file. Please try a text-selectable PDF.",
        )

    async with use_user_groq_context(current_user["sub"]) as groq_ctx:
        if use_groq:
            if groq_ctx.source == "user_secret":
                if groq_ctx.is_blocked:
                    raise HTTPException(
                        status_code=400,
                        detail=groq_ctx.block_reason
                        or "Your Groq API key is blocked or quota is exhausted. Update your API key in Secrets.",
                    )
                if not groq_ctx.api_key:
                    raise HTTPException(
                        status_code=400,
                        detail="use_groq=true but GROQ_API_KEY is not configured in Secrets or on the server.",
                    )
            elif not getattr(get_settings(), "groq_api_key", None):
                raise HTTPException(
                    status_code=400,
                    detail="use_groq=true but GROQ_API_KEY is not configured on the server.",
                )

        parsed, blank_fields, parser = await parse_resume_text_to_profile_ai(
            text, links=links, prefer_groq=use_groq
        )
    saved_profile = None

    if apply:
        db = get_db()
        profile_update = {
            **parsed,
            "user_id": current_user["sub"],
            "updated_at": datetime.utcnow(),
        }
        result = await db.profiles.update_one(
            {"user_id": current_user["sub"]},
            {"$set": profile_update},
            upsert=True,
        )
        if not result.acknowledged:
            raise HTTPException(status_code=500, detail="Failed to save parsed profile.")
        saved_profile = await db.profiles.find_one({"user_id": current_user["sub"]})
        if saved_profile:
            saved_profile.pop("_id", None)

    return {
        "parsed": parsed,
        "profile": saved_profile,
        "blank_fields": blank_fields,
        "applied": apply,
        "char_count": len(text),
        "parser": parser,
        "message": (
            "Resume mapped directly to your profile. Blank fields can be filled manually below."
            if apply
            else "Resume parsed and mapped to profile fields. Review and save below."
        ),
    }
