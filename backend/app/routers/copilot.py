"""
backend/app/routers/copilot.py
AI Resume Copilot Chatbot endpoints with persistent LangGraph MongoDB checkpointing,
thread management, SSE streaming, and HITL patch status tracking.
"""

from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.agents.copilot_agent import (
    _ensure_thread_record,
    delete_user_copilot_thread,
    get_user_copilot_thread,
    list_user_copilot_threads,
    run_copilot_chat,
    update_copilot_patch_status,
)
from app.core.security import get_current_user
from app.models.copilot import (
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotPatchStatusUpdateRequest,
    CopilotThreadCreateRequest,
    CopilotThreadDetail,
    CopilotThreadSummary,
)

router = APIRouter(prefix="/api/v1/copilot", tags=["copilot"])
legacy_chat_router = APIRouter(tags=["copilot"], include_in_schema=False)


@router.get("/threads", response_model=list[CopilotThreadSummary])
async def list_threads(
    resume_id: Optional[str] = Query(default=None, max_length=128),
    current_user: dict = Depends(get_current_user),
):
    """List persistent Copilot conversation threads for the authenticated user."""
    return await list_user_copilot_threads(current_user["sub"], resume_id=resume_id)


@router.post("/threads", response_model=CopilotThreadSummary)
async def create_thread(
    body: Optional[CopilotThreadCreateRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    """Create a new persistent Copilot thread scoped to the user (and optional resume)."""
    req = body or CopilotThreadCreateRequest()
    doc = await _ensure_thread_record(
        user_id=current_user["sub"],
        resume_id=req.resume_id,
        title=req.title,
    )
    doc.pop("_id", None)
    return doc


@router.get("/threads/{thread_id}", response_model=CopilotThreadDetail)
async def get_thread(
    thread_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Restore full persisted message history & patch previews from LangGraph checkpoint."""
    detail = await get_user_copilot_thread(current_user["sub"], thread_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Copilot thread not found.")
    return detail


@router.delete("/threads/{thread_id}")
async def delete_thread(
    thread_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Delete a Copilot thread and its LangGraph checkpoints."""
    deleted = await delete_user_copilot_thread(current_user["sub"], thread_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Copilot thread not found.")
    return {"deleted": True, "thread_id": thread_id}


@router.post("/chat", response_model=CopilotChatResponse)
@legacy_chat_router.post("/api/chat", response_model=CopilotChatResponse)
async def copilot_chat(
    body: CopilotChatRequest,
    current_user: dict = Depends(get_current_user),
):
    """Send a message to the AI Resume Copilot and persist the turn via LangGraph checkpointer."""
    try:
        return await run_copilot_chat(
            user_id=current_user["sub"],
            message=body.message,
            thread_id=body.thread_id,
            resume_id=body.resume_id,
            job_description=body.job_description,
            resume_snapshot=body.resume_snapshot,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/chat/stream")
async def copilot_chat_stream(
    body: CopilotChatRequest,
    current_user: dict = Depends(get_current_user),
):
    """SSE streaming endpoint for the AI Resume Copilot."""

    async def event_generator():
        yield f"data: {json.dumps({'type': 'status', 'message': 'Checking guardrails and loading resume context…'})}\n\n"
        try:
            result = await run_copilot_chat(
                user_id=current_user["sub"],
                message=body.message,
                thread_id=body.thread_id,
                resume_id=body.resume_id,
                job_description=body.job_description,
                resume_snapshot=body.resume_snapshot,
            )
            reply = result["reply"]
            words = reply.split(" ")
            chunk_size = 6
            for i in range(0, len(words), chunk_size):
                part = " ".join(words[i : i + chunk_size])
                if i + chunk_size < len(words):
                    part += " "
                yield f"data: {json.dumps({'type': 'delta', 'delta': part})}\n\n"
                await asyncio.sleep(0.01)
            yield f"data: {json.dumps({'type': 'done', **result})}\n\n"
        except PermissionError as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': f'Copilot error: {exc}'})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.patch("/threads/{thread_id}/patches/{patch_id}")
async def update_patch_status(
    thread_id: str,
    patch_id: str,
    body: CopilotPatchStatusUpdateRequest,
    current_user: dict = Depends(get_current_user),
):
    """Persist Apply / Dismiss state for a Copilot patch preview in the LangGraph checkpoint."""
    updated = await update_copilot_patch_status(
        user_id=current_user["sub"],
        thread_id=thread_id,
        patch_id=patch_id,
        status=body.status,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Copilot thread or patch not found.")
    return updated
