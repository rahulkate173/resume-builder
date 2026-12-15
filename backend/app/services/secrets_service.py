"""
backend/app/services/secrets_service.py
Per-user Gemini API key management, async execution context, and token/block observability.
"""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from app.core.config import get_settings
from app.core.database import get_db
from app.core.secret_crypto import (
    decrypt_secret,
    encrypt_secret,
    fingerprint_api_key,
    mask_api_key,
)
from app.models.secret import (
    GeminiSecretPatchRequest,
    GeminiSecretStatusResponse,
    GeminiSecretUpsertRequest,
    GroqSecretPatchRequest,
    GroqSecretStatusResponse,
    GroqSecretUpsertRequest,
    ObservabilityAgentBreakdown,
    ObservabilityKeyHistoryItem,
    ObservabilityResponse,
    ObservabilitySummary,
    ObservabilityTimelinePoint,
    SupermemorySecretPatchRequest,
    SupermemorySecretStatusResponse,
    SupermemorySecretUpsertRequest,
)

DEFAULT_FREE_TIER_TOKEN_LIMIT = 250_000


class GeminiKeyBlockedError(RuntimeError):
    """Raised when the user's Gemini API key is blocked or free-tier quota is exhausted."""


class GroqKeyBlockedError(RuntimeError):
    """Raised when the user's Groq API key is blocked or quota is exhausted."""


@dataclass
class GeminiExecutionContext:
    user_id: Optional[str] = None
    api_key: Optional[str] = None
    key_fingerprint: str = ""
    masked_key: str = ""
    key_label: str = ""
    model: str = ""
    source: Literal["user_secret", "server_env", "none"] = "none"
    is_blocked: bool = False
    block_reason: Optional[str] = None


_active_gemini_context: ContextVar[Optional[GeminiExecutionContext]] = ContextVar(
    "active_gemini_context", default=None
)
_active_agent_name: ContextVar[str] = ContextVar("active_agent_name", default="unknown")


def get_active_gemini_context() -> Optional[GeminiExecutionContext]:
    return _active_gemini_context.get()


def get_active_agent_name() -> str:
    return _active_agent_name.get()


@contextmanager
def use_agent_name(agent_name: str):
    token = _active_agent_name.set(agent_name)
    try:
        yield
    finally:
        _active_agent_name.reset(token)


def has_effective_gemini(settings_obj: Any = None) -> bool:
    """Return True if a per-user secret key OR configured server Gemini key is active."""
    ctx = _active_gemini_context.get()
    if ctx is not None:
        if ctx.source == "user_secret":
            return bool(ctx.api_key)
        if ctx.source == "server_env":
            # Respect patched/overridden settings_obj in tests if provided
            if settings_obj is not None and hasattr(settings_obj, "has_gemini"):
                return bool(settings_obj.has_gemini)
            return bool(ctx.api_key)
        # source == "none": also honor test monkeypatches on settings_obj
        if settings_obj is not None and hasattr(settings_obj, "has_gemini"):
            return bool(settings_obj.has_gemini)
        return False

    effective_settings = settings_obj or get_settings()
    return bool(getattr(effective_settings, "has_gemini", False))


def get_effective_gemini_api_key(settings_obj: Any = None) -> Optional[str]:
    """Return the active Gemini API key (user secret takes precedence over server env)."""
    ctx = _active_gemini_context.get()
    if ctx is not None and ctx.api_key:
        return ctx.api_key
    effective_settings = settings_obj or get_settings()
    return getattr(effective_settings, "gemini_api_key", None)


async def resolve_user_gemini_context(user_id: Optional[str]) -> GeminiExecutionContext:
    """Resolve the active Gemini API key for a user from DB, falling back to server env."""
    settings = get_settings()
    if user_id:
        try:
            db = get_db()
            doc = await db.user_secrets.find_one({"user_id": user_id})
            if doc and doc.get("encrypted_key"):
                try:
                    raw_key = decrypt_secret(doc["encrypted_key"])
                except ValueError:
                    raw_key = ""
                if raw_key:
                    return GeminiExecutionContext(
                        user_id=user_id,
                        api_key=raw_key,
                        key_fingerprint=doc.get("key_fingerprint") or fingerprint_api_key(raw_key),
                        masked_key=doc.get("masked_key") or mask_api_key(raw_key),
                        key_label=doc.get("label") or "Primary Gemini Key",
                        source="user_secret",
                        is_blocked=doc.get("status") == "blocked",
                        block_reason=doc.get("block_reason"),
                    )
        except RuntimeError:
            # Database may not be initialized in pure unit tests.
            pass

    if settings.has_gemini and settings.gemini_api_key:
        return GeminiExecutionContext(
            user_id=user_id,
            api_key=settings.gemini_api_key,
            key_fingerprint="server-env",
            masked_key=mask_api_key(settings.gemini_api_key),
            key_label="Server Default Key",
            source="server_env",
            is_blocked=False,
        )

    return GeminiExecutionContext(user_id=user_id, source="none")


@asynccontextmanager
async def use_user_gemini_context(user_id: Optional[str]):
    """Bind a user's resolved Gemini API key to the current async execution context."""
    ctx = await resolve_user_gemini_context(user_id)
    token = _active_gemini_context.set(ctx)
    try:
        yield ctx
    finally:
        _active_gemini_context.reset(token)


# ── Groq execution context ──────────────────────────────────────────────────

_active_groq_context: ContextVar[Optional[GeminiExecutionContext]] = ContextVar(
    "active_groq_context", default=None
)


def get_active_groq_context() -> Optional[GeminiExecutionContext]:
    """Return the active Groq execution context (if any)."""
    return _active_groq_context.get()


def has_effective_groq(settings_obj: Any = None) -> bool:
    """Return True if a per-user secret key OR configured server Groq key is active."""
    ctx = _active_groq_context.get()
    if ctx is not None:
        if ctx.source == "user_secret":
            return bool(ctx.api_key)
        if ctx.source == "server_env":
            if settings_obj is not None and hasattr(settings_obj, "has_groq"):
                return bool(settings_obj.has_groq)
            return bool(ctx.api_key)
        if settings_obj is not None and hasattr(settings_obj, "has_groq"):
            return bool(settings_obj.has_groq)
        return False

    effective_settings = settings_obj or get_settings()
    return bool(getattr(effective_settings, "has_groq", False))


def get_effective_groq_api_key(settings_obj: Any = None) -> Optional[str]:
    """Return the active Groq API key (user secret takes precedence over server env)."""
    ctx = _active_groq_context.get()
    if ctx is not None and ctx.api_key:
        return ctx.api_key
    effective_settings = settings_obj or get_settings()
    return getattr(effective_settings, "groq_api_key", None)


async def resolve_user_groq_context(user_id: Optional[str]) -> GeminiExecutionContext:
    """Resolve the active Groq API key for a user from DB, falling back to server env."""
    settings = get_settings()
    if user_id:
        try:
            db = get_db()
            doc = await db.user_secrets.find_one({"user_id": user_id})
            if doc and doc.get("groq_encrypted_key"):
                try:
                    raw_key = decrypt_secret(doc["groq_encrypted_key"])
                except ValueError:
                    raw_key = ""
                if raw_key:
                    return GeminiExecutionContext(
                        user_id=user_id,
                        api_key=raw_key,
                        key_fingerprint=doc.get("groq_key_fingerprint")
                        or fingerprint_api_key(raw_key),
                        masked_key=doc.get("groq_masked_key") or mask_api_key(raw_key),
                        key_label=doc.get("groq_label") or "Primary Groq Key",
                        model=doc.get("groq_model") or settings.groq_agent_model,
                        source="user_secret",
                        is_blocked=doc.get("groq_status") == "blocked",
                        block_reason=doc.get("groq_block_reason"),
                    )
        except RuntimeError:
            # Database may not be initialized in pure unit tests.
            pass

    if settings.has_groq and settings.groq_api_key:
        return GeminiExecutionContext(
            user_id=user_id,
            api_key=settings.groq_api_key,
            key_fingerprint="server-env",
            masked_key=mask_api_key(settings.groq_api_key),
            key_label="Server Default Key",
            model=settings.groq_agent_model,
            source="server_env",
            is_blocked=False,
        )

    return GeminiExecutionContext(user_id=user_id, source="none")


@asynccontextmanager
async def use_user_groq_context(user_id: Optional[str]):
    """Bind a user's resolved Groq API key to the current async execution context."""
    ctx = await resolve_user_groq_context(user_id)
    token = _active_groq_context.set(ctx)
    try:
        yield ctx
    finally:
        _active_groq_context.reset(token)


# ── Supermemory execution context ───────────────────────────────────────────


@dataclass
class SupermemoryExecutionContext:
    user_id: Optional[str] = None
    api_key: Optional[str] = None
    key_fingerprint: str = ""
    masked_key: str = ""
    key_label: str = ""
    source: Literal["user_secret", "server_env", "none"] = "none"


_active_supermemory_context: ContextVar[Optional[SupermemoryExecutionContext]] = ContextVar(
    "active_supermemory_context", default=None
)


def get_active_supermemory_context() -> Optional[SupermemoryExecutionContext]:
    """Return the active Supermemory execution context (if any)."""
    return _active_supermemory_context.get()


def has_effective_supermemory(settings_obj: Any = None) -> bool:
    """Return True if a per-user secret key OR configured server Supermemory key is active."""
    ctx = _active_supermemory_context.get()
    if ctx is not None:
        if ctx.source == "user_secret":
            return bool(ctx.api_key)
        if ctx.source == "server_env":
            if settings_obj is not None and hasattr(settings_obj, "has_supermemory"):
                return bool(settings_obj.has_supermemory)
            return bool(ctx.api_key)
        if settings_obj is not None and hasattr(settings_obj, "has_supermemory"):
            return bool(settings_obj.has_supermemory)
        return False

    effective_settings = settings_obj or get_settings()
    return bool(getattr(effective_settings, "has_supermemory", False))


def get_effective_supermemory_api_key(settings_obj: Any = None) -> Optional[str]:
    """Return the active Supermemory API key (user secret takes precedence over server env)."""
    ctx = _active_supermemory_context.get()
    if ctx is not None and ctx.api_key:
        return ctx.api_key
    effective_settings = settings_obj or get_settings()
    raw = getattr(effective_settings, "supermemory_api_key", None)
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


async def resolve_user_supermemory_context(
    user_id: Optional[str],
) -> SupermemoryExecutionContext:
    """Resolve the active Supermemory API key for a user from DB, falling back to server env."""
    settings = get_settings()
    if user_id:
        try:
            db = get_db()
            doc = await db.user_secrets.find_one({"user_id": user_id})
            if doc and doc.get("supermemory_encrypted_key"):
                try:
                    raw_key = decrypt_secret(doc["supermemory_encrypted_key"])
                except ValueError:
                    raw_key = ""
                if raw_key:
                    return SupermemoryExecutionContext(
                        user_id=user_id,
                        api_key=raw_key,
                        key_fingerprint=doc.get("supermemory_key_fingerprint")
                        or fingerprint_api_key(raw_key),
                        masked_key=doc.get("supermemory_masked_key")
                        or mask_api_key(raw_key),
                        key_label=doc.get("supermemory_label")
                        or "Primary Supermemory Key",
                        source="user_secret",
                    )
        except RuntimeError:
            pass

    if settings.has_supermemory and settings.supermemory_api_key:
        raw_env = settings.supermemory_api_key.strip()
        return SupermemoryExecutionContext(
            user_id=user_id,
            api_key=raw_env,
            key_fingerprint="server-env",
            masked_key=mask_api_key(raw_env),
            key_label="Server Default Key",
            source="server_env",
        )

    return SupermemoryExecutionContext(user_id=user_id, source="none")


@asynccontextmanager
async def use_user_supermemory_context(user_id: Optional[str]):
    """Bind a user's resolved Supermemory API key to the current async execution context."""
    ctx = await resolve_user_supermemory_context(user_id)
    token = _active_supermemory_context.set(ctx)
    try:
        yield ctx
    finally:
        _active_supermemory_context.reset(token)


# ── GitHub OAuth execution context ──────────────────────────────────────────


@dataclass
class GitHubExecutionContext:
    user_id: Optional[str] = None
    access_token: Optional[str] = None
    github_login: str = ""
    token_fingerprint: str = ""
    masked_token: str = ""
    scopes: tuple[str, ...] = ()
    source: Literal["user_oauth", "server_env", "none"] = "none"
    is_revoked: bool = False


_active_github_context: ContextVar[Optional[GitHubExecutionContext]] = ContextVar(
    "active_github_context", default=None
)


def get_active_github_context() -> Optional[GitHubExecutionContext]:
    """Return the active GitHub OAuth execution context (if any)."""
    return _active_github_context.get()


def has_effective_github(settings_obj: Any = None) -> bool:
    """Return True if a per-user GitHub OAuth token OR server GitHub token is active."""
    ctx = _active_github_context.get()
    if ctx is not None:
        if ctx.source == "user_oauth":
            return bool(ctx.access_token) and not ctx.is_revoked
        if ctx.source == "server_env":
            if settings_obj is not None and hasattr(settings_obj, "has_github"):
                return bool(settings_obj.has_github)
            return bool(ctx.access_token)
        if settings_obj is not None and hasattr(settings_obj, "has_github"):
            return bool(settings_obj.has_github)
        return False

    effective_settings = settings_obj or get_settings()
    return bool(getattr(effective_settings, "has_github", False))


def get_effective_github_token(settings_obj: Any = None) -> Optional[str]:
    """Return the active GitHub token (user OAuth token takes precedence over server env)."""
    ctx = _active_github_context.get()
    if ctx is not None and ctx.access_token and not ctx.is_revoked:
        return ctx.access_token
    effective_settings = settings_obj or get_settings()
    return getattr(effective_settings, "github_access_token", None)


async def resolve_user_github_context(user_id: Optional[str]) -> GitHubExecutionContext:
    """Resolve the active GitHub OAuth token for a user from DB, falling back to server env."""
    settings = get_settings()
    if user_id:
        try:
            db = get_db()
            doc = await db.user_secrets.find_one({"user_id": user_id})
            if doc:
                oauth_status = doc.get("github_oauth_status", "not_configured")
                if doc.get("github_oauth_encrypted_token") and oauth_status != "revoked":
                    try:
                        raw_token = decrypt_secret(doc["github_oauth_encrypted_token"])
                    except ValueError:
                        raw_token = ""
                    if raw_token:
                        return GitHubExecutionContext(
                            user_id=user_id,
                            access_token=raw_token,
                            github_login=doc.get("github_oauth_login") or "",
                            token_fingerprint=doc.get("github_oauth_token_fingerprint")
                            or fingerprint_api_key(raw_token),
                            masked_token=doc.get("github_oauth_masked_token")
                            or mask_api_key(raw_token),
                            scopes=tuple(doc.get("github_oauth_scopes") or ()),
                            source="user_oauth",
                            is_revoked=False,
                        )
        except RuntimeError:
            pass

    if settings.has_github and settings.github_access_token:
        raw_env = settings.github_access_token
        return GitHubExecutionContext(
            user_id=user_id,
            access_token=raw_env,
            token_fingerprint="server-env",
            masked_token=mask_api_key(raw_env),
            source="server_env",
            is_revoked=False,
        )

    return GitHubExecutionContext(user_id=user_id, source="none")


@asynccontextmanager
async def use_user_github_context(user_id: Optional[str]):
    """Bind a user's resolved GitHub OAuth token to the current async execution context."""
    ctx = await resolve_user_github_context(user_id)
    token = _active_github_context.set(ctx)
    try:
        yield ctx
    finally:
        _active_github_context.reset(token)


def extract_token_usage(
    response: Any,
    prompt_text: str = "",
    output_text: str = "",
) -> tuple[int, int, int, bool]:
    """
    Extract (prompt_tokens, completion_tokens, total_tokens, estimated) from an LLM response.
    Supports LangChain AIMessage.usage_metadata, response_metadata, and character fallback.
    """
    usage = getattr(response, "usage_metadata", None)
    if isinstance(usage, dict):
        prompt_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        if total_tokens > 0 or prompt_tokens > 0 or completion_tokens > 0:
            return prompt_tokens, completion_tokens, total_tokens, False

    resp_meta = getattr(response, "response_metadata", None)
    if isinstance(resp_meta, dict):
        meta_usage = resp_meta.get("usage_metadata") or resp_meta.get("token_usage")
        if isinstance(meta_usage, dict):
            prompt_tokens = int(
                meta_usage.get("prompt_token_count")
                or meta_usage.get("input_tokens")
                or meta_usage.get("prompt_tokens")
                or 0
            )
            completion_tokens = int(
                meta_usage.get("candidates_token_count")
                or meta_usage.get("output_tokens")
                or meta_usage.get("completion_tokens")
                or 0
            )
            total_tokens = int(
                meta_usage.get("total_token_count")
                or meta_usage.get("total_tokens")
                or (prompt_tokens + completion_tokens)
            )
            if total_tokens > 0 or prompt_tokens > 0 or completion_tokens > 0:
                return prompt_tokens, completion_tokens, total_tokens, False

    # Fallback estimation when mock or provider omits token metadata
    prompt_est = max(1, len(prompt_text) // 4) if prompt_text else 0
    output_est = max(1, len(output_text) // 4) if output_text else 0
    return prompt_est, output_est, prompt_est + output_est, True


def classify_gemini_error(exc: Exception) -> tuple[bool, str, str]:
    """
    Determine whether an exception indicates the API key is blocked, invalid,
    rate-limited, or its free tier quota is exhausted.
    Returns (is_blocked, error_code, human_reason).
    """
    name = type(exc).__name__
    msg = str(exc) or name
    haystack = f"{name} {msg}".lower()

    transient_markers = (
        "deadline_exceeded",
        "deadline exceeded",
        "504",
        "503",
        "502",
        "unavailable",
        "high demand",
        "overloaded",
        "server is busy",
        "model is busy",
        "too busy",
        "busy",
        "over capacity",
        "timed out",
        "timeout",
    )
    if any(marker in haystack for marker in transient_markers) and "429" not in haystack and "quota" not in haystack:
        return False, "model_unavailable", f"Transient model demand/availability error ({name}): {msg[:180]}"

    quota_markers = (
        "resource_exhausted",
        "resourceexhausted",
        "429",
        "quota",
        "rate limit",
        "rate_limit",
        "ratelimit",
        "free tier",
        "free_tier",
        "limit exceeded",
        "quota exceeded",
        "too many requests",
    )
    auth_markers = (
        "api_key_invalid",
        "api key not valid",
        "invalid api key",
        "permission_denied",
        "permissiondenied",
        "403",
        "401",
        "expired",
        "revoked",
        "billing",
    )

    if any(marker in haystack for marker in quota_markers):
        return True, "quota_exhausted", f"Quota / free-tier limit reached ({name}): {msg[:180]}"
    if any(marker in haystack for marker in auth_markers):
        return True, "key_blocked_or_invalid", f"API key rejected or blocked ({name}): {msg[:180]}"
    return False, name, msg[:180]


def is_transient_gemini_error(exc: Exception) -> bool:
    """Return True for temporary 503/busy/high-demand/timeout/model-availability errors."""
    haystack = f"{type(exc).__name__} {exc}".lower()
    transient_markers = (
        "503",
        "502",
        "504",
        "500",
        "unavailable",
        "high demand",
        "overloaded",
        "server is busy",
        "model is busy",
        "too busy",
        "busy",
        "over capacity",
        "capacity",
        "try again",
        "temporarily",
        "timed out",
        "timeout",
        "deadline_exceeded",
        "deadline exceeded",
        "connection",
        "not found",
        "404",
    )
    return any(marker in haystack for marker in transient_markers)


def is_transient_groq_error(exc: Exception) -> bool:
    """Return True for transient Groq server-busy, timeout, or short-lived TPM/RPM burst errors."""
    if is_transient_gemini_error(exc):
        return True
    haystack = f"{type(exc).__name__} {exc}".lower()
    # Short-lived Groq rate/burst limits (429 / try again in Xs / rate_limit_exceeded)
    # should back off exponentially rather than failing on the first attempt, unless
    # credentials/billing/hard quota are permanently invalid.
    hard_quota = any(m in haystack for m in ("quota exceeded", "billing", "insufficient_quota", "invalid api key", "401", "403"))
    if hard_quota:
        return False
    return any(m in haystack for m in ("429", "rate_limit", "rate limit", "too many requests", "tokens per minute", "requests per minute"))


async def record_gemini_usage(
    *,
    status: Literal["success", "blocked", "error"],
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    latency_ms: int = 0,
    agent: Optional[str] = None,
    model_name: Optional[str] = None,
    block_reason: Optional[str] = None,
    error_code: Optional[str] = None,
    estimated: bool = False,
) -> None:
    """Persist a token/status observability event and mark user key blocked if needed."""
    ctx = _active_gemini_context.get()
    if ctx is None or not ctx.user_id:
        return

    try:
        db = get_db()
    except RuntimeError:
        return

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    settings = get_settings()
    resolved_agent = agent or _active_agent_name.get() or "unknown"

    event = {
        "user_id": ctx.user_id,
        "key_fingerprint": ctx.key_fingerprint or "unknown",
        "masked_key": ctx.masked_key or "",
        "key_label": ctx.key_label or "Gemini Key",
        "source": ctx.source,
        "model": model_name or settings.gemini_model,
        "agent": resolved_agent,
        "status": status,
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(total_tokens),
        "latency_ms": int(latency_ms),
        "block_reason": block_reason,
        "error_code": error_code,
        "estimated": estimated,
        "created_at": now,
    }
    try:
        await db.gemini_usage_events.insert_one(event)
        if status == "blocked" and ctx.source == "user_secret":
            ctx.is_blocked = True
            ctx.block_reason = block_reason
            await db.user_secrets.update_one(
                {"user_id": ctx.user_id},
                {
                    "$set": {
                        "status": "blocked",
                        "blocked_at": now,
                        "block_reason": block_reason or "Gemini API key blocked or quota exhausted.",
                        "updated_at": now,
                    },
                    "$inc": {"block_count": 1},
                },
            )
    except Exception:
        # Observability persistence must never crash the caller
        pass


# ── Secret CRUD + Observability Queries ───────────────────────────────────────

async def _current_key_metrics(user_id: str, key_fingerprint: str) -> tuple[int, int]:
    if not key_fingerprint:
        return 0, 0
    db = get_db()
    cursor = db.gemini_usage_events.find(
        {"user_id": user_id, "key_fingerprint": key_fingerprint}
    )
    docs = await cursor.to_list(length=5000)
    tokens = sum(int(doc.get("total_tokens", 0)) for doc in docs)
    return tokens, len(docs)


async def get_gemini_secret_status(user_id: str) -> GeminiSecretStatusResponse:
    db = get_db()
    settings = get_settings()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    default_model = (doc or {}).get("model") or settings.gemini_model
    if not doc or not doc.get("encrypted_key"):
        return GeminiSecretStatusResponse(
            has_key=False,
            status="not_configured",
            free_tier_token_limit=DEFAULT_FREE_TIER_TOKEN_LIMIT,
            model=default_model,
            server_fallback_available=settings.has_gemini,
        )

    fp = doc.get("key_fingerprint", "")
    tokens, requests_count = await _current_key_metrics(user_id, fp)
    status_value = doc.get("status", "active")
    if status_value not in ("active", "blocked"):
        status_value = "active"

    return GeminiSecretStatusResponse(
        has_key=True,
        masked_key=doc.get("masked_key", ""),
        key_fingerprint=fp,
        label=doc.get("label", "Primary Gemini Key"),
        status=status_value,
        blocked_at=doc.get("blocked_at"),
        block_reason=doc.get("block_reason"),
        block_count=int(doc.get("block_count", 0)),
        free_tier_token_limit=int(doc.get("free_tier_token_limit", DEFAULT_FREE_TIER_TOKEN_LIMIT)),
        tokens_consumed_current_key=tokens,
        requests_current_key=requests_count,
        model=doc.get("model") or settings.gemini_model,
        server_fallback_available=settings.has_gemini,
        updated_at=doc.get("updated_at"),
    )


async def upsert_gemini_secret(
    user_id: str,
    body: GeminiSecretUpsertRequest,
) -> GeminiSecretStatusResponse:
    db = get_db()
    settings = get_settings()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    fp = fingerprint_api_key(body.api_key)
    masked = mask_api_key(body.api_key)
    encrypted = encrypt_secret(body.api_key)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "user_id": user_id,
                "encrypted_key": encrypted,
                "masked_key": masked,
                "key_fingerprint": fp,
                "label": body.label,
                "model": body.model or settings.gemini_model,
                "free_tier_token_limit": body.free_tier_token_limit,
                "status": "active",
                "blocked_at": None,
                "block_reason": None,
                "block_count": 0,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )
    return await get_gemini_secret_status(user_id)


async def patch_gemini_secret(
    user_id: str,
    body: GeminiSecretPatchRequest,
) -> Optional[GeminiSecretStatusResponse]:
    db = get_db()
    existing = await db.user_secrets.find_one({"user_id": user_id})
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if not existing and not body.api_key and body.model is None:
        return None

    updates: dict[str, Any] = {"user_id": user_id, "updated_at": now}
    if body.api_key is not None:
        updates["encrypted_key"] = encrypt_secret(body.api_key)
        updates["masked_key"] = mask_api_key(body.api_key)
        updates["key_fingerprint"] = fingerprint_api_key(body.api_key)
        updates["status"] = "active"
        updates["blocked_at"] = None
        updates["block_reason"] = None
        updates["block_count"] = 0

    if body.label is not None:
        updates["label"] = body.label
    if body.model is not None:
        updates["model"] = body.model
    if body.free_tier_token_limit is not None:
        updates["free_tier_token_limit"] = body.free_tier_token_limit

    if not existing:
        updates.setdefault("label", "Primary Gemini Key")
        updates.setdefault("model", get_settings().gemini_model)
        updates.setdefault("free_tier_token_limit", DEFAULT_FREE_TIER_TOKEN_LIMIT)
        updates.setdefault("created_at", now)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {"$set": updates},
        upsert=True,
    )
    return await get_gemini_secret_status(user_id)


async def reactivate_gemini_secret(user_id: str) -> Optional[GeminiSecretStatusResponse]:
    db = get_db()
    existing = await db.user_secrets.find_one({"user_id": user_id})
    if not existing or not existing.get("encrypted_key"):
        return None

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "status": "active",
                "blocked_at": None,
                "block_reason": None,
                "updated_at": now,
            }
        },
    )
    return await get_gemini_secret_status(user_id)


async def delete_gemini_secret(user_id: str) -> bool:
    db = get_db()
    result = await db.user_secrets.delete_one({"user_id": user_id})
    return result.deleted_count > 0


# ── Groq secret CRUD (stored alongside Gemini in the same user_secrets doc) ──


async def _default_groq_settings() -> tuple[Any, str]:
    from app.core.config import get_settings

    settings = get_settings()
    return settings, settings.groq_agent_model


async def get_groq_secret_status(user_id: str) -> GroqSecretStatusResponse:
    """Return masked status for the current user's Groq API key."""
    db = get_db()
    settings, default_model = await _default_groq_settings()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    default_model = (doc or {}).get("groq_model") or default_model
    if not doc or not doc.get("groq_encrypted_key"):
        return GroqSecretStatusResponse(
            has_key=False,
            status="not_configured",
            model=default_model,
            server_fallback_available=settings.has_groq,
        )

    fp = doc.get("groq_key_fingerprint", "")
    status_value = doc.get("groq_status", "active")
    if status_value not in ("active", "blocked"):
        status_value = "active"

    return GroqSecretStatusResponse(
        has_key=True,
        masked_key=doc.get("groq_masked_key", ""),
        key_fingerprint=fp,
        label=doc.get("groq_label", "Primary Groq Key"),
        status=status_value,
        blocked_at=doc.get("groq_blocked_at"),
        block_reason=doc.get("groq_block_reason"),
        block_count=int(doc.get("groq_block_count", 0)),
        model=doc.get("groq_model") or default_model,
        server_fallback_available=settings.has_groq,
        updated_at=doc.get("updated_at"),
    )


async def upsert_groq_secret(
    user_id: str,
    body: GroqSecretUpsertRequest,
) -> GroqSecretStatusResponse:
    """Save or replace the user's Groq API key."""
    db = get_db()
    settings, default_model = await _default_groq_settings()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    fp = fingerprint_api_key(body.api_key)
    masked = mask_api_key(body.api_key)
    encrypted = encrypt_secret(body.api_key)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "user_id": user_id,
                "groq_encrypted_key": encrypted,
                "groq_masked_key": masked,
                "groq_key_fingerprint": fp,
                "groq_label": body.label,
                "groq_model": body.model or default_model,
                "groq_status": "active",
                "groq_blocked_at": None,
                "groq_block_reason": None,
                "groq_block_count": 0,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )
    return await get_groq_secret_status(user_id)


async def patch_groq_secret(
    user_id: str,
    body: GroqSecretPatchRequest,
) -> Optional[GroqSecretStatusResponse]:
    """Partially update the user's Groq secret (replace key, edit label, or model)."""
    db = get_db()
    settings, default_model = await _default_groq_settings()
    existing = await db.user_secrets.find_one({"user_id": user_id})
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if not existing and not body.api_key and body.model is None:
        return None

    updates: dict[str, Any] = {"user_id": user_id, "updated_at": now}
    if body.api_key is not None:
        updates["groq_encrypted_key"] = encrypt_secret(body.api_key)
        updates["groq_masked_key"] = mask_api_key(body.api_key)
        updates["groq_key_fingerprint"] = fingerprint_api_key(body.api_key)
        updates["groq_status"] = "active"
        updates["groq_blocked_at"] = None
        updates["groq_block_reason"] = None
        updates["groq_block_count"] = 0

    if body.label is not None:
        updates["groq_label"] = body.label
    if body.model is not None:
        updates["groq_model"] = body.model

    if not existing:
        updates.setdefault("groq_label", "Primary Groq Key")
        updates.setdefault("groq_model", default_model)
        updates.setdefault("created_at", now)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {"$set": updates},
        upsert=True,
    )
    return await get_groq_secret_status(user_id)


async def delete_groq_secret(user_id: str) -> bool:
    """Delete the user's stored Groq API key."""
    db = get_db()
    result = await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "groq_encrypted_key": None,
                "groq_masked_key": "",
                "groq_key_fingerprint": "",
                "groq_label": "",
                "groq_model": None,
                "groq_status": "not_configured",
                "groq_blocked_at": None,
                "groq_block_reason": None,
                "groq_block_count": 0,
                "updated_at": datetime.now(timezone.utc).replace(tzinfo=None),
            }
        },
    )
    return result.matched_count > 0


# ── Supermemory secret CRUD ──────────────────────────────────────────────────


async def get_supermemory_secret_status(user_id: str) -> SupermemorySecretStatusResponse:
    """Return masked status for the current user's Supermemory API key."""
    db = get_db()
    settings = get_settings()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    if not doc or not doc.get("supermemory_encrypted_key"):
        return SupermemorySecretStatusResponse(
            has_key=False,
            status="not_configured",
            server_fallback_available=settings.has_supermemory,
        )

    return SupermemorySecretStatusResponse(
        has_key=True,
        masked_key=doc.get("supermemory_masked_key", ""),
        key_fingerprint=doc.get("supermemory_key_fingerprint", ""),
        label=doc.get("supermemory_label", "Primary Supermemory Key"),
        status="active",
        server_fallback_available=settings.has_supermemory,
        updated_at=doc.get("supermemory_updated_at") or doc.get("updated_at"),
    )


async def upsert_supermemory_secret(
    user_id: str,
    body: SupermemorySecretUpsertRequest,
) -> SupermemorySecretStatusResponse:
    """Save or replace the user's encrypted Supermemory API key."""
    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    fp = fingerprint_api_key(body.api_key)
    masked = mask_api_key(body.api_key)
    encrypted = encrypt_secret(body.api_key)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "user_id": user_id,
                "supermemory_encrypted_key": encrypted,
                "supermemory_masked_key": masked,
                "supermemory_key_fingerprint": fp,
                "supermemory_label": body.label,
                "supermemory_status": "active",
                "supermemory_updated_at": now,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )
    return await get_supermemory_secret_status(user_id)


async def patch_supermemory_secret(
    user_id: str,
    body: SupermemorySecretPatchRequest,
) -> Optional[SupermemorySecretStatusResponse]:
    """Partially update the user's Supermemory secret (replace key or edit label)."""
    db = get_db()
    existing = await db.user_secrets.find_one({"user_id": user_id})
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if not existing and not body.api_key:
        return None

    updates: dict[str, Any] = {
        "user_id": user_id,
        "supermemory_updated_at": now,
        "updated_at": now,
    }
    if body.api_key is not None:
        updates["supermemory_encrypted_key"] = encrypt_secret(body.api_key)
        updates["supermemory_masked_key"] = mask_api_key(body.api_key)
        updates["supermemory_key_fingerprint"] = fingerprint_api_key(body.api_key)
        updates["supermemory_status"] = "active"
    if body.label is not None:
        updates["supermemory_label"] = body.label

    if not existing:
        updates.setdefault("supermemory_label", "Primary Supermemory Key")
        updates.setdefault("created_at", now)

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {"$set": updates},
        upsert=True,
    )
    return await get_supermemory_secret_status(user_id)


async def delete_supermemory_secret(user_id: str) -> bool:
    """Delete the user's stored Supermemory API key."""
    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    result = await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "supermemory_encrypted_key": None,
                "supermemory_masked_key": "",
                "supermemory_key_fingerprint": "",
                "supermemory_label": "",
                "supermemory_status": "not_configured",
                "supermemory_updated_at": now,
                "updated_at": now,
            }
        },
    )
    return result.matched_count > 0


async def get_gemini_observability(
    user_id: str,
    *,
    scope: Literal["all", "current"] = "all",
    limit: int = 100,
) -> ObservabilityResponse:
    db = get_db()
    secret_status = await get_gemini_secret_status(user_id)

    query: dict[str, Any] = {"user_id": user_id}
    if scope == "current" and secret_status.key_fingerprint:
        query["key_fingerprint"] = secret_status.key_fingerprint

    cursor = db.gemini_usage_events.find(query).sort("created_at", -1).limit(max(1, min(limit, 500)))
    raw_events = await cursor.to_list(length=max(1, min(limit, 500)))
    events_asc = list(reversed(raw_events))

    # For key history, always summarize across all events for the user
    if scope == "current":
        all_cursor = db.gemini_usage_events.find({"user_id": user_id}).sort("created_at", -1).limit(500)
        all_events = list(reversed(await all_cursor.to_list(length=500)))
    else:
        all_events = events_asc

    timeline: list[ObservabilityTimelinePoint] = []
    cumulative = 0
    total_prompt = 0
    total_completion = 0
    total_tokens = 0
    successful_requests = 0
    blocked_events_count = 0
    agent_map: dict[str, dict[str, Any]] = {}

    for ev in events_asc:
        p_tok = int(ev.get("prompt_tokens", 0))
        c_tok = int(ev.get("completion_tokens", 0))
        t_tok = int(ev.get("total_tokens", p_tok + c_tok))
        cumulative += t_tok
        total_prompt += p_tok
        total_completion += c_tok
        total_tokens += t_tok

        ev_status = ev.get("status", "success")
        if ev_status not in ("success", "blocked", "error"):
            ev_status = "error"
        if ev_status == "success":
            successful_requests += 1
        elif ev_status == "blocked":
            blocked_events_count += 1

        ts = ev.get("created_at") or datetime.now(timezone.utc).replace(tzinfo=None)
        label = ts.strftime("%m/%d %H:%M") if isinstance(ts, datetime) else str(ts)
        agent_name = str(ev.get("agent") or "unknown")

        timeline.append(
            ObservabilityTimelinePoint(
                timestamp=ts,
                label=label,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                cumulative_tokens=cumulative,
                status=ev_status,
                agent=agent_name,
                key_fingerprint=str(ev.get("key_fingerprint") or ""),
                masked_key=str(ev.get("masked_key") or ""),
                block_reason=ev.get("block_reason"),
                latency_ms=int(ev.get("latency_ms", 0)),
            )
        )

        bucket = agent_map.setdefault(
            agent_name,
            {
                "agent": agent_name,
                "total_tokens": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "requests": 0,
                "blocked_count": 0,
            },
        )
        bucket["total_tokens"] += t_tok
        bucket["prompt_tokens"] += p_tok
        bucket["completion_tokens"] += c_tok
        bucket["requests"] += 1
        if ev_status == "blocked":
            bucket["blocked_count"] += 1

    key_map: dict[str, dict[str, Any]] = {}
    for ev in all_events:
        fp = str(ev.get("key_fingerprint") or "unknown")
        p_tok = int(ev.get("prompt_tokens", 0))
        c_tok = int(ev.get("completion_tokens", 0))
        t_tok = int(ev.get("total_tokens", p_tok + c_tok))
        ev_status = ev.get("status", "success")
        ts = ev.get("created_at")

        item = key_map.setdefault(
            fp,
            {
                "key_fingerprint": fp,
                "masked_key": str(ev.get("masked_key") or ""),
                "label": str(ev.get("key_label") or "Gemini Key"),
                "status": "server_env" if fp == "server-env" else "replaced",
                "tokens_consumed": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "requests": 0,
                "blocked_count": 0,
                "blocked_at": None,
                "block_reason": None,
                "last_used_at": None,
            },
        )
        item["tokens_consumed"] += t_tok
        item["prompt_tokens"] += p_tok
        item["completion_tokens"] += c_tok
        item["requests"] += 1
        item["last_used_at"] = ts
        if ev_status == "blocked":
            item["blocked_count"] += 1
            item["blocked_at"] = ts
            item["block_reason"] = ev.get("block_reason")
            item["status"] = "blocked"

    if secret_status.has_key and secret_status.key_fingerprint:
        active_fp = secret_status.key_fingerprint
        active_entry = key_map.setdefault(
            active_fp,
            {
                "key_fingerprint": active_fp,
                "masked_key": secret_status.masked_key,
                "label": secret_status.label,
                "status": secret_status.status,
                "tokens_consumed": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "requests": 0,
                "blocked_count": secret_status.block_count,
                "blocked_at": secret_status.blocked_at,
                "block_reason": secret_status.block_reason,
                "last_used_at": secret_status.updated_at,
            },
        )
        active_entry["status"] = secret_status.status
        active_entry["label"] = secret_status.label
        active_entry["masked_key"] = secret_status.masked_key
        if secret_status.blocked_at:
            active_entry["blocked_at"] = secret_status.blocked_at
        if secret_status.block_reason:
            active_entry["block_reason"] = secret_status.block_reason

    limit_tokens = secret_status.free_tier_token_limit or DEFAULT_FREE_TIER_TOKEN_LIMIT
    quota_pct = round(min(100.0, (secret_status.tokens_consumed_current_key / limit_tokens) * 100.0), 2)

    by_agent = sorted(
        (ObservabilityAgentBreakdown(**v) for v in agent_map.values()),
        key=lambda item: item.total_tokens,
        reverse=True,
    )
    key_history = sorted(
        (ObservabilityKeyHistoryItem(**v) for v in key_map.values()),
        key=lambda item: item.last_used_at or datetime.min,
        reverse=True,
    )

    summary = ObservabilitySummary(
        total_tokens=total_tokens,
        prompt_tokens=total_prompt,
        completion_tokens=total_completion,
        current_key_tokens=secret_status.tokens_consumed_current_key,
        current_key_requests=secret_status.requests_current_key,
        total_requests=len(timeline),
        successful_requests=successful_requests,
        blocked_events_count=blocked_events_count,
        key_status=secret_status.status,
        blocked_at=secret_status.blocked_at,
        block_reason=secret_status.block_reason,
        free_tier_token_limit=limit_tokens,
        quota_used_percent=quota_pct,
        key_fingerprint=secret_status.key_fingerprint,
        masked_key=secret_status.masked_key,
        label=secret_status.label,
    )

    return ObservabilityResponse(
        summary=summary,
        timeline=timeline,
        by_agent=by_agent,
        key_history=key_history,
    )
