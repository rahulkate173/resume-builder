"""
backend/app/routers/jd_resume.py
JD-Based Resume Generation endpoint with SSE streaming.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import ipaddress
import json
import logging
import re
import time
from typing import Any, AsyncGenerator, Awaitable, Callable, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.services.template_loader import (
    TemplateDownloadError,
    find_template_meta,
    is_custom_template_key,
    use_user_template,
)
from app.agents.jd_resume_pipeline import (
    _web_search_agent,
    get_jd_pipeline_state,
    prepare_jd_hitl_preview,
    resume_jd_pipeline_stream,
    run_jd_pipeline_stream,
)
from app.agents.resume_orchestrator import (
    get_orchestrator_thread_state,
    resume_orchestrator_hitl,
    run_resume_orchestrator,
)

router = APIRouter(prefix="/api/v1/jd-resume", tags=["jd-resume"])


def _normalize_optional_company_url(value: Any) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", cleaned) and not cleaned.lower().startswith(
        ("http://", "https://")
    ):
        raise ValueError("Company website URL must use http:// or https://.")
    if not cleaned.lower().startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in ("http", "https") or not hostname or parsed.fragment:
        raise ValueError("Please enter a valid company website URL (e.g. https://stripe.com).")
    if hostname in ("localhost",) or hostname.endswith(".local"):
        raise ValueError("Company website URL must be a public web domain.")
    try:
        ip = ipaddress.ip_address(hostname)
        if not ip.is_global:
            raise ValueError("Company website URL must be a public web domain.")
    except ValueError as exc:
        if "public web domain" in str(exc):
            raise
        if "." not in hostname:
            raise ValueError("Please enter a valid company website domain (e.g. https://stripe.com).")
    return cleaned.rstrip("/")


class JDPrepareRequest(BaseModel):
    job_role:        str = Field(..., min_length=1, max_length=200)
    company:         str = Field(..., min_length=1, max_length=200)
    company_url:     Optional[str] = Field(default=None, max_length=512)
    job_description: str = Field(..., min_length=10, max_length=10000)

    @field_validator("company_url", mode="before")
    @classmethod
    def validate_company_url(cls, value: Any) -> Optional[str]:
        return _normalize_optional_company_url(value)


class JDResumeRequest(BaseModel):
    job_role:                  str = Field(..., min_length=1, max_length=200)
    company:                   str = Field(..., min_length=1, max_length=200)
    company_url:               Optional[str] = Field(default=None, max_length=512)
    job_description:           str = Field(..., min_length=10, max_length=10000)
    template_key:              str = "executive"
    verified_company_info:     Optional[str] = Field(default=None, max_length=2000)
    selected_profile_projects: Optional[list[dict[str, Any]]] = None
    selected_github_repos:     Optional[list[dict[str, Any]]] = None
    selected_experience:       Optional[list[dict[str, Any]]] = None
    selected_skills:           Optional[list[str]] = None
    selected_languages:        Optional[list[str]] = None
    max_projects:              int = Field(default=2, ge=0, le=6)
    human_feedback:            str = Field(default="", max_length=2000)
    user_prompt:               str = Field(default="", max_length=2000)
    enable_hitl:               bool = False
    hitl_approved:             Optional[bool] = None
    sync_selected_to_supermemory: bool = True

    @field_validator("company_url", mode="before")
    @classmethod
    def validate_company_url(cls, value: Any) -> Optional[str]:
        return _normalize_optional_company_url(value)


class JDHitlResumeRequest(BaseModel):
    thread_id:                 str = Field(..., min_length=1, max_length=128)
    approved:                  bool = True
    abort:                     bool = False
    human_feedback:            str = Field(default="", max_length=2000)
    user_prompt:               str = Field(default="", max_length=2000)
    template_key:              Optional[str] = None
    verified_company_info:     Optional[str] = Field(default=None, max_length=2000)
    selected_profile_projects: Optional[list[dict[str, Any]]] = None
    selected_github_repos:     Optional[list[dict[str, Any]]] = None
    repo_search_query:         Optional[str] = Field(default=None, max_length=300)
    search_different_repos:    bool = False
    selected_experience:       Optional[list[dict[str, Any]]] = None
    selected_skills:           Optional[list[str]] = None
    selected_languages:        Optional[list[str]] = None
    max_projects:              Optional[int] = Field(default=None, ge=0, le=6)


class OrchestratorGenerateRequest(BaseModel):
    role: str = Field(..., min_length=1, max_length=200)
    url: Optional[str] = Field(default=None, max_length=512)
    jd: str = Field(..., min_length=10, max_length=10000)
    template: str = "auto"
    company: str = ""
    enable_hitl: bool = True
    require_profile_sync_check: bool = True
    max_projects: int = Field(default=2, ge=0, le=6)
    max_revisions: int = Field(default=3, ge=1, le=5)

    @field_validator("url", mode="before")
    @classmethod
    def validate_url(cls, value: Any) -> Optional[str]:
        return _normalize_optional_company_url(value)


class OrchestratorHitlResumeRequest(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=128)
    approved: bool = True
    abort: bool = False
    target: Optional[str] = None
    human_feedback: str = Field(default="", max_length=2000)
    user_prompt: str = Field(default="", max_length=2000)
    template: Optional[str] = None
    selected_github_repos: Optional[list[dict[str, Any]]] = None
    selected_profile_projects: Optional[list[dict[str, Any]]] = None
    selected_experience: Optional[list[dict[str, Any]]] = None
    selected_skills: Optional[list[str]] = None
    search_different_repos: Optional[bool] = None
    repo_search_query: Optional[str] = None


# ── POST /jd-resume/prepare (HITL pre-flight discovery) ───────────────────────

@router.post("/prepare")
async def prepare_jd_resume(
    body: JDPrepareRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Gather company intel and ranked GitHub repositories so the user can verify
    the company info and choose projects (up to max_projects) before generation.
    """
    db = get_db()
    user_id = current_user["sub"]
    profile = await db.profiles.find_one({"user_id": user_id}) or {}
    profile.pop("_id", None)
    return await prepare_jd_hitl_preview(
        job_role=body.job_role,
        company=body.company,
        job_description=body.job_description,
        profile=profile,
        user_id=user_id,
        company_url=body.company_url,
    )


# ── POST /jd-resume/company-search (re-verify company) ────────────────────────

@router.post("/company-search")
async def research_company_for_jd(
    body: JDPrepareRequest,
    current_user: dict = Depends(get_current_user),
):
    """Re-run web search for a refined company name / website URL during HITL verification."""
    _ = current_user
    company_info = await _web_search_agent(
        body.job_role,
        body.company,
        body.job_description,
        company_url=body.company_url,
    )
    return {
        "company": body.company,
        "company_url": body.company_url or "",
        "company_info": company_info,
        "tavily_used": bool(get_settings().has_tavily),
    }


# ── POST /jd-resume/generate  (SSE streaming) ─────────────────────────────────

async def _sse_with_keepalive(
    source_gen: AsyncGenerator[dict[str, Any], None],
    *,
    trace_label: str,
    keepalive_seconds: float = 15.0,
    on_close: Optional[Callable[[], Awaitable[Any]]] = None,
) -> AsyncGenerator[str, None]:
    """Stream SSE JSON events while emitting periodic keepalive comments to prevent proxy timeouts."""
    t0 = time.monotonic()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def _pump() -> None:
        try:
            async for item in source_gen:
                await queue.put(("data", item))
            await queue.put(("end", None))
        except Exception as exc:
            await queue.put(("error", exc))

    pump_task = asyncio.create_task(_pump())
    yield ": stream-open\n\n"
    try:
        while True:
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue

            if kind == "data":
                yield f"data: {json.dumps(payload)}\n\n"
            elif kind == "error":
                logger.warning("[GEN-TRACE] %s error dt=%.2fs err=%s", trace_label, time.monotonic() - t0, payload)
                err = {"type": "error", "message": str(payload), "percent": 0}
                yield f"data: {json.dumps(err)}\n\n"
                break
            else:
                logger.info("[GEN-TRACE] %s finished dt=%.2fs", trace_label, time.monotonic() - t0)
                break
    finally:
        if not pump_task.done():
            pump_task.cancel()
            try:
                await pump_task
            except asyncio.CancelledError:
                pass
        if on_close is not None:
            await on_close()


@router.post("/generate")
async def generate_jd_resume(
    body: JDResumeRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Start the 7-agent JD-based resume pipeline.
    Returns Server-Sent Events (text/event-stream) with pipeline progress.

    Each event is a JSON line:
      { agent, message, percent, data, ts }

    Final event has type="done" and includes resume_id.
    """
    db      = get_db()
    user_id = current_user["sub"]

    logger.info(
        "[GEN-TRACE] POST /jd-resume/generate template_id=%s role=%r company=%r jd_chars=%d",
        body.template_key,
        body.job_role,
        body.company,
        len(body.job_description or ""),
    )

    cleaned_tpl = (body.template_key or "").strip().lower()
    is_auto_tpl = cleaned_tpl in ("", "auto", "agent_select", "agent")
    if (
        not is_auto_tpl
        and not is_custom_template_key(cleaned_tpl)
        and find_template_meta(cleaned_tpl) is None
    ):
        raise HTTPException(
            status_code=400,
            detail=f"Template '{body.template_key}' not found in templates_index.json.",
        )

    exit_stack = AsyncExitStack()
    staged_temp_dir = None
    if not is_auto_tpl:
        try:
            staged_temp_dir = await exit_stack.enter_async_context(
                use_user_template(cleaned_tpl, user_id=user_id)
            )
        except TemplateDownloadError as exc:
            await exit_stack.aclose()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except Exception as exc:
            await exit_stack.aclose()
            raise HTTPException(status_code=502, detail=f"Template load failed: {exc}") from exc

    # Load user profile
    profile = await db.profiles.find_one({"user_id": user_id}) or {}
    profile.pop("_id", None)

    gen = run_jd_pipeline_stream(
        job_role=body.job_role,
        company=body.company,
        job_description=body.job_description,
        profile=profile,
        user_id=user_id,
        template_key=body.template_key,
        company_url=body.company_url,
        verified_company_info=body.verified_company_info,
        selected_profile_projects=body.selected_profile_projects,
        selected_github_repos=body.selected_github_repos,
        selected_experience=body.selected_experience,
        selected_skills=body.selected_skills,
        selected_languages=body.selected_languages,
        max_projects=body.max_projects,
        human_feedback=body.human_feedback,
        user_prompt=body.user_prompt,
        enable_hitl_interrupts=body.enable_hitl,
        hitl_approved=body.hitl_approved,
        sync_selected_to_supermemory=body.sync_selected_to_supermemory,
        template_dir=staged_temp_dir,
    )

    return StreamingResponse(
        _sse_with_keepalive(
            gen,
            trace_label=f"generate:{body.template_key}",
            on_close=exit_stack.aclose,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control":  "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── POST /jd-resume/hitl/resume (SSE streaming HITL feedback/retry loop) ─────

@router.post("/hitl/resume")
async def resume_jd_resume_hitl(
    body: JDHitlResumeRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Resume a paused Human-in-the-Loop LangGraph session (`thread_id`) with
    human feedback, a new prompt, or edited projects/experience/skills/template.
    """
    user_id = current_user["sub"]
    saved = await get_jd_pipeline_state(body.thread_id)
    if not saved:
        raise HTTPException(status_code=404, detail="HITL session not found or expired.")
    if saved.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to resume this session.")

    resume_payload: dict[str, Any] = {
        "approved": body.approved,
        "abort": body.abort,
        "human_feedback": body.human_feedback,
        "user_prompt": body.user_prompt,
        "search_different_repos": body.search_different_repos,
    }
    if body.template_key is not None:
        resume_payload["template_key"] = body.template_key
    if body.verified_company_info is not None:
        resume_payload["verified_company_info"] = body.verified_company_info
    if body.selected_profile_projects is not None:
        resume_payload["selected_profile_projects"] = body.selected_profile_projects
    if body.selected_github_repos is not None:
        resume_payload["selected_github_repos"] = body.selected_github_repos
    if body.repo_search_query is not None:
        resume_payload["repo_search_query"] = body.repo_search_query
    if body.selected_experience is not None:
        resume_payload["selected_experience"] = body.selected_experience
    if body.selected_skills is not None:
        resume_payload["selected_skills"] = body.selected_skills
    if body.selected_languages is not None:
        resume_payload["selected_languages"] = body.selected_languages
    if body.max_projects is not None:
        resume_payload["max_projects"] = body.max_projects

    logger.info(
        "[GEN-TRACE] POST /jd-resume/hitl/resume thread_id=%s template_id=%s approved=%s",
        body.thread_id,
        body.template_key,
        body.approved,
    )
    gen = resume_jd_pipeline_stream(
        thread_id=body.thread_id,
        user_id=user_id,
        resume_payload=resume_payload,
    )

    return StreamingResponse(
        _sse_with_keepalive(gen, trace_label=f"hitl_resume:{body.thread_id}"),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/orchestrate")
async def orchestrate_resume_generation(
    body: OrchestratorGenerateRequest,
    current_user: dict = Depends(get_current_user),
):
    """Run the Resume Generation & LLMOps Orchestrator graph."""
    return await run_resume_orchestrator(
        user_id=current_user["sub"],
        role=body.role,
        url=body.url,
        jd=body.jd,
        template=body.template,
        company=body.company,
        enable_hitl=body.enable_hitl,
        require_profile_sync_check=body.require_profile_sync_check,
        max_projects=body.max_projects,
        max_revisions=body.max_revisions,
    )


@router.post("/orchestrate/hitl/resume")
async def resume_orchestrator_session(
    body: OrchestratorHitlResumeRequest,
    current_user: dict = Depends(get_current_user),
):
    """Resume the HITL preview loop back to Ranker or Writer without re-running Profile Validation."""
    saved = await get_orchestrator_thread_state(body.thread_id)
    if not saved:
        raise HTTPException(status_code=404, detail="Orchestrator HITL session not found or expired.")
    if saved.get("user_id") != current_user["sub"]:
        raise HTTPException(status_code=403, detail="Not authorized to resume this session.")
    decision = body.model_dump(exclude={"thread_id"}, exclude_none=True)
    return await resume_orchestrator_hitl(thread_id=body.thread_id, decision=decision)
