"""
backend/app/routers/jd_resume.py
JD-Based Resume Generation endpoint with SSE streaming.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.agents.jd_resume_pipeline import (
    _web_search_agent,
    prepare_jd_hitl_preview,
    run_jd_pipeline_stream,
)

router = APIRouter(prefix="/api/v1/jd-resume", tags=["jd-resume"])


class JDPrepareRequest(BaseModel):
    job_role:        str = Field(..., min_length=1, max_length=200)
    company:         str = Field(..., min_length=1, max_length=200)
    job_description: str = Field(..., min_length=10, max_length=10000)


class JDResumeRequest(BaseModel):
    job_role:                  str = Field(..., min_length=1, max_length=200)
    company:                   str = Field(..., min_length=1, max_length=200)
    job_description:           str = Field(..., min_length=10, max_length=10000)
    template_key:              str = "executive"
    verified_company_info:     Optional[str] = Field(default=None, max_length=2000)
    selected_profile_projects: Optional[list[dict[str, Any]]] = None
    selected_github_repos:     Optional[list[dict[str, Any]]] = None
    max_projects:              int = Field(default=2, ge=0, le=6)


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
    )


# ── POST /jd-resume/company-search (re-verify company) ────────────────────────

@router.post("/company-search")
async def research_company_for_jd(
    body: JDPrepareRequest,
    current_user: dict = Depends(get_current_user),
):
    """Re-run web search for a refined company name during HITL verification."""
    _ = current_user
    company_info = await _web_search_agent(
        body.job_role,
        body.company,
        body.job_description,
    )
    return {
        "company": body.company,
        "company_info": company_info,
        "tavily_used": bool(get_settings().has_tavily),
    }


# ── POST /jd-resume/generate  (SSE streaming) ─────────────────────────────────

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

    # Load user profile
    profile = await db.profiles.find_one({"user_id": user_id}) or {}
    profile.pop("_id", None)

    async def event_stream():
        try:
            async for step in run_jd_pipeline_stream(
                job_role=body.job_role,
                company=body.company,
                job_description=body.job_description,
                profile=profile,
                user_id=user_id,
                template_key=body.template_key,
                verified_company_info=body.verified_company_info,
                selected_profile_projects=body.selected_profile_projects,
                selected_github_repos=body.selected_github_repos,
                max_projects=body.max_projects,
            ):
                yield f"data: {json.dumps(step)}\n\n"
        except Exception as e:
            err = {"type": "error", "message": str(e), "percent": 0}
            yield f"data: {json.dumps(err)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":  "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
