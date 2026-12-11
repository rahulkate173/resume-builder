"""
backend/app/models/secret.py
Pydantic v2 models for per-user API secrets and LLM observability.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


SecretStatus = Literal["not_configured", "active", "blocked"]


class GeminiSecretUpsertRequest(BaseModel):
    api_key: str = Field(..., min_length=10, max_length=256)
    label: str = Field(default="Primary Gemini Key", min_length=1, max_length=60)
    model: Optional[str] = Field(default=None, min_length=1, max_length=100)
    free_tier_token_limit: int = Field(default=250_000, ge=100, le=100_000_000)

    @field_validator("api_key")
    @classmethod
    def strip_api_key(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Gemini API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Gemini API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_label(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned or "Primary Gemini Key"

    @field_validator("model")
    @classmethod
    def strip_model(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value else None


class GeminiSecretPatchRequest(BaseModel):
    api_key: Optional[str] = Field(default=None, min_length=10, max_length=256)
    label: Optional[str] = Field(default=None, min_length=1, max_length=60)
    model: Optional[str] = Field(default=None, min_length=1, max_length=100)
    free_tier_token_limit: Optional[int] = Field(default=None, ge=100, le=100_000_000)

    @field_validator("api_key")
    @classmethod
    def strip_optional_api_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Gemini API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Gemini API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_optional_label(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or "Primary Gemini Key"

    @field_validator("model")
    @classmethod
    def strip_optional_model(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value else None


class GeminiSecretStatusResponse(BaseModel):
    has_key: bool = False
    masked_key: str = ""
    key_fingerprint: str = ""
    label: str = ""
    status: SecretStatus = "not_configured"
    blocked_at: Optional[datetime] = None
    block_reason: Optional[str] = None
    block_count: int = 0
    free_tier_token_limit: int = 250_000
    tokens_consumed_current_key: int = 0
    requests_current_key: int = 0
    model: str = ""
    server_fallback_available: bool = False
    updated_at: Optional[datetime] = None


# ── Groq secrets ──────────────────────────────────────────────────────────────


class GroqSecretUpsertRequest(BaseModel):
    api_key: str = Field(..., min_length=10, max_length=256)
    label: str = Field(default="Primary Groq Key", min_length=1, max_length=60)
    model: Optional[str] = Field(default=None, min_length=1, max_length=100)

    @field_validator("api_key")
    @classmethod
    def strip_api_key(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Groq API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Groq API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_label(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned or "Primary Groq Key"

    @field_validator("model")
    @classmethod
    def strip_model(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value else None


class GroqSecretPatchRequest(BaseModel):
    api_key: Optional[str] = Field(default=None, min_length=10, max_length=256)
    label: Optional[str] = Field(default=None, min_length=1, max_length=60)
    model: Optional[str] = Field(default=None, min_length=1, max_length=100)

    @field_validator("api_key")
    @classmethod
    def strip_optional_api_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Groq API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Groq API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_optional_label(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or "Primary Groq Key"

    @field_validator("model")
    @classmethod
    def strip_optional_model(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value else None


class GroqSecretStatusResponse(BaseModel):
    has_key: bool = False
    masked_key: str = ""
    key_fingerprint: str = ""
    label: str = ""
    status: SecretStatus = "not_configured"
    blocked_at: Optional[datetime] = None
    block_reason: Optional[str] = None
    block_count: int = 0
    model: str = ""
    server_fallback_available: bool = False
    updated_at: Optional[datetime] = None


# ── Supermemory secrets ───────────────────────────────────────────────────────


class SupermemorySecretUpsertRequest(BaseModel):
    api_key: str = Field(..., min_length=10, max_length=512)
    label: str = Field(default="Primary Supermemory Key", min_length=1, max_length=60)

    @field_validator("api_key")
    @classmethod
    def strip_api_key(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Supermemory API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Supermemory API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_label(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned or "Primary Supermemory Key"


class SupermemorySecretPatchRequest(BaseModel):
    api_key: Optional[str] = Field(default=None, min_length=10, max_length=512)
    label: Optional[str] = Field(default=None, min_length=1, max_length=60)

    @field_validator("api_key")
    @classmethod
    def strip_optional_api_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Supermemory API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Supermemory API key must not contain whitespace.")
        return cleaned

    @field_validator("label")
    @classmethod
    def strip_optional_label(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or "Primary Supermemory Key"


class SupermemorySecretStatusResponse(BaseModel):
    has_key: bool = False
    masked_key: str = ""
    key_fingerprint: str = ""
    label: str = ""
    status: SecretStatus = "not_configured"
    server_fallback_available: bool = False
    updated_at: Optional[datetime] = None


class GitHubOAuthSecretStatusResponse(BaseModel):
    connected: bool = False
    status: Literal["not_configured", "active", "revoked", "insufficient_scope"] = "not_configured"
    status_reason: Optional[str] = None
    github_login: str = ""
    masked_token: str = ""
    token_fingerprint: str = ""
    granted_scopes: list[str] = Field(default_factory=list)
    has_private_repo_access: bool = False
    server_fallback_available: bool = False
    updated_at: Optional[datetime] = None


class ObservabilityTimelinePoint(BaseModel):
    timestamp: datetime
    label: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cumulative_tokens: int = 0
    status: Literal["success", "blocked", "error"] = "success"
    agent: str = "unknown"
    key_fingerprint: str = ""
    masked_key: str = ""
    block_reason: Optional[str] = None
    latency_ms: int = 0


class ObservabilityAgentBreakdown(BaseModel):
    agent: str
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    requests: int = 0
    blocked_count: int = 0


class ObservabilityKeyHistoryItem(BaseModel):
    key_fingerprint: str
    masked_key: str = ""
    label: str = ""
    status: Literal["active", "blocked", "replaced", "server_env"] = "active"
    tokens_consumed: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    requests: int = 0
    blocked_count: int = 0
    blocked_at: Optional[datetime] = None
    block_reason: Optional[str] = None
    last_used_at: Optional[datetime] = None


class ObservabilitySummary(BaseModel):
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    current_key_tokens: int = 0
    current_key_requests: int = 0
    total_requests: int = 0
    successful_requests: int = 0
    blocked_events_count: int = 0
    key_status: SecretStatus = "not_configured"
    blocked_at: Optional[datetime] = None
    block_reason: Optional[str] = None
    free_tier_token_limit: int = 250_000
    quota_used_percent: float = 0.0
    key_fingerprint: str = ""
    masked_key: str = ""
    label: str = ""


class ObservabilityResponse(BaseModel):
    summary: ObservabilitySummary
    timeline: list[ObservabilityTimelinePoint] = Field(default_factory=list)
    by_agent: list[ObservabilityAgentBreakdown] = Field(default_factory=list)
    key_history: list[ObservabilityKeyHistoryItem] = Field(default_factory=list)
