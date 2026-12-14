"""
backend/app/models/copilot.py
Pydantic v2 schemas for the AI Resume Copilot Chatbot, persistent threads,
and structured HITL resume section patch previews.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PatchStatus = Literal["pending", "applied", "dismissed"]
PatchSection = Literal[
    "professional_summary",
    "experience",
    "projects",
    "skills",
    "education",
    "achievements",
    "certifications",
]


class CopilotPatchPreview(BaseModel):
    id: str
    section: PatchSection
    title: str
    summary: str = ""
    before: str = ""
    after: str = ""
    patch_data: dict[str, Any] = Field(default_factory=dict)
    status: PatchStatus = "pending"


class CopilotMessageItem(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: str
    model_used: str = ""
    fallback_used: bool = False
    blocked: bool = False
    patches: list[CopilotPatchPreview] = Field(default_factory=list)


class CopilotChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=6000)
    thread_id: Optional[str] = Field(default=None, max_length=128)
    resume_id: Optional[str] = Field(default=None, max_length=128)
    job_description: Optional[str] = Field(default=None, max_length=10000)
    resume_snapshot: Optional[dict[str, Any]] = None


class CopilotChatResponse(BaseModel):
    thread_id: str
    message_id: str
    reply: str
    patches: list[CopilotPatchPreview] = Field(default_factory=list)
    model_used: str = ""
    fallback_used: bool = False
    blocked: bool = False
    created_at: str


class CopilotThreadCreateRequest(BaseModel):
    resume_id: Optional[str] = Field(default=None, max_length=128)
    title: Optional[str] = Field(default=None, max_length=120)


class CopilotThreadSummary(BaseModel):
    thread_id: str
    title: str
    resume_id: Optional[str] = None
    message_count: int = 0
    last_message: str = ""
    created_at: datetime
    updated_at: datetime


class CopilotThreadDetail(BaseModel):
    thread_id: str
    title: str
    resume_id: Optional[str] = None
    messages: list[CopilotMessageItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CopilotPatchStatusUpdateRequest(BaseModel):
    status: Literal["applied", "dismissed"]
