"""Shared LangChain integration for Gemini-backed agents with transient 503 retry & model fallback."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import inspect
import logging
import re
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

from app.core.config import get_settings
from app.core.langsmith import configure_langsmith_env
from app.services.secrets_service import (
    GeminiKeyBlockedError,
    GroqKeyBlockedError,
    classify_gemini_error,
    extract_token_usage,
    get_active_agent_name,
    get_active_gemini_context,
    get_active_groq_context,
    get_effective_gemini_api_key,
    get_effective_groq_api_key,
    is_transient_gemini_error,
    is_transient_groq_error,
    record_gemini_usage,
)

_active_model_override: ContextVar[Optional[str]] = ContextVar(
    "active_gemini_model_override", default=None
)
_llm_progress_callback: ContextVar[Optional[Callable[[dict[str, Any]], Any]]] = ContextVar(
    "llm_progress_callback", default=None
)
_RETRY_AFTER_RE = re.compile(
    r"(?:retry[-_\s]?after|try again in|retry in|retryDelay[\"']?\s*[:=]\s*[\"']?)\s*(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds?)?",
    re.I,
)


@contextmanager
def use_llm_progress_callback(callback: Optional[Callable[[dict[str, Any]], Any]]):
    """Register a per-task callback receiving LLM start, exponential backoff, and fallback events."""
    token = _llm_progress_callback.set(callback)
    try:
        yield
    finally:
        _llm_progress_callback.reset(token)


async def _emit_llm_progress(event: dict[str, Any]) -> None:
    cb = _llm_progress_callback.get()
    if cb is None:
        return
    try:
        res = cb(event)
        if inspect.isawaitable(res):
            await res
    except Exception:
        pass


def _extract_retry_after_seconds(exc: Optional[Exception]) -> float:
    if exc is None:
        return 0.0
    match = _RETRY_AFTER_RE.search(str(exc))
    if not match:
        return 0.0
    try:
        value = float(match.group(1))
    except (TypeError, ValueError):
        return 0.0
    unit = (match.group(2) or "s").lower()
    if unit == "ms":
        value /= 1000.0
    return max(0.0, value)


def compute_exponential_backoff(
    attempt: int,
    base_delay: float,
    max_delay: float = 24.0,
    exc: Optional[Exception] = None,
) -> float:
    """Compute Antigravity-style truncated exponential backoff (base * 2^(attempt-1))."""
    if base_delay <= 0:
        return 0.0
    exp_delay = base_delay * (2 ** max(0, attempt - 1))
    hinted = _extract_retry_after_seconds(exc)
    cap = max(base_delay, max_delay)
    return min(cap, round(max(exp_delay, hinted), 2))


def get_active_gemini_model() -> str:
    """Return the active Gemini model ID (override if falling back, else configured primary)."""
    override = _active_model_override.get()
    if override:
        return override
    return get_settings().gemini_model


def _candidate_models() -> list[str]:
    settings = get_settings()
    candidates = [settings.gemini_model, *getattr(settings, "gemini_fallback_models", [])]
    ordered: list[str] = []
    for name in candidates:
        cleaned = (name or "").strip()
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)
    return ordered or ["gemini-3.5-flash", "gemini-3.5-flash-lite"]


def build_chat_model(
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
):
    """Create a LangChain chat model configured for Gemini."""
    settings = get_settings()
    effective_key = api_key or get_effective_gemini_api_key(settings)
    if not effective_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    effective_model = model or get_active_gemini_model()
    from langchain_google_genai import ChatGoogleGenerativeAI

    thinking_kwargs: dict = {}
    model_lower = effective_model.lower()
    if "gemini-3" in model_lower:
        thinking_kwargs["thinking_level"] = "minimal"
    elif "gemini-2.5" in model_lower:
        thinking_kwargs["thinking_budget"] = 0

    return ChatGoogleGenerativeAI(
        model=effective_model,
        google_api_key=effective_key,
        temperature=temperature,
        max_output_tokens=max_tokens,
        timeout=45.0,
        max_retries=0,
        include_thoughts=False,
        **thinking_kwargs,
    )


def _supports_config_kwarg(model: Any) -> bool:
    try:
        sig = inspect.signature(model.ainvoke)
    except (TypeError, ValueError):
        return True
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == "config":
            return True
    return False


async def _ainvoke_model(model: Any, messages: list[Any], run_config: dict[str, Any]) -> Any:
    if _supports_config_kwarg(model):
        return await model.ainvoke(messages, config=run_config)
    return await model.ainvoke(messages)


async def invoke_chat(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    agent_name: Optional[str] = None,
) -> str:
    """
    Invoke Gemini through LangChain with transient 503 backoff retries and automatic
    fallback to lighter Gemini 3.x models before failing.
    """
    from langchain_core.messages import HumanMessage, SystemMessage

    ctx = get_active_gemini_context()
    if ctx is not None and ctx.source == "user_secret" and ctx.is_blocked:
        raise GeminiKeyBlockedError(
            ctx.block_reason
            or "Your Gemini API key is blocked or free-tier quota is exhausted. Update your API key in Secrets."
        )

    settings = get_settings()
    configure_langsmith_env(settings)
    models = _candidate_models()
    max_primary_trials = max(1, int(getattr(settings, "gemini_max_retries", 4)))
    base_delay = max(0.0, float(getattr(settings, "gemini_retry_base_delay_seconds", 1.5)))
    max_delay = max(base_delay, float(getattr(settings, "gemini_retry_max_delay_seconds", 24.0)))
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt),
    ]
    effective_agent = agent_name or get_active_agent_name() or "gemini_chat"

    started = time.monotonic()
    last_exc: Optional[Exception] = None
    last_model = models[0]

    for model_idx, candidate_model in enumerate(models):
        trials = max_primary_trials if model_idx == 0 else 2
        token = _active_model_override.set(candidate_model)
        try:
            for attempt in range(1, trials + 1):
                last_model = candidate_model
                try:
                    await _emit_llm_progress(
                        {
                            "provider": "gemini",
                            "phase": "fallback" if model_idx > 0 and attempt == 1 else "calling",
                            "agent": effective_agent,
                            "model": candidate_model,
                            "attempt": attempt,
                            "max_attempts": trials,
                        }
                    )
                    run_config = {
                        "run_name": f"gemini:{effective_agent}",
                        "tags": ["gemini", effective_agent],
                        "metadata": {
                            "agent": effective_agent,
                            "model": candidate_model,
                            "attempt": attempt,
                        },
                    }
                    chat_model = build_chat_model(
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    t_call = time.monotonic()
                    logger.info(
                        "[GEN-TRACE] gemini invoke start agent=%s model=%s attempt=%d/%d prompt_chars=%d",
                        effective_agent,
                        candidate_model,
                        attempt,
                        trials,
                        len(system_prompt) + len(user_prompt),
                    )
                    response = await asyncio.wait_for(
                        _ainvoke_model(chat_model, messages, run_config),
                        timeout=50.0,
                    )
                    logger.info(
                        "[GEN-TRACE] gemini invoke ok agent=%s model=%s dt=%.2fs",
                        effective_agent,
                        candidate_model,
                        time.monotonic() - t_call,
                    )

                    latency_ms = int((time.monotonic() - started) * 1000)
                    if isinstance(response.content, str):
                        text = response.content
                    else:
                        text = "".join(
                            part.get("text", "")
                            for part in response.content
                            if isinstance(part, dict)
                        )

                    prompt_tokens, completion_tokens, total_tokens, estimated = extract_token_usage(
                        response,
                        f"{system_prompt}\n{user_prompt}",
                        text,
                    )
                    await record_gemini_usage(
                        status="success",
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        latency_ms=latency_ms,
                        agent=agent_name,
                        model_name=candidate_model,
                        estimated=estimated,
                    )
                    return text
                except Exception as exc:
                    last_exc = exc
                    logger.warning(
                        "[GEN-TRACE] gemini invoke err agent=%s model=%s attempt=%d dt=%.2fs err=%s",
                        effective_agent,
                        candidate_model,
                        attempt,
                        time.monotonic() - started,
                        str(exc)[:180],
                    )
                    is_blocked, error_code, reason = classify_gemini_error(exc)
                    if is_blocked:
                        latency_ms = int((time.monotonic() - started) * 1000)
                        await record_gemini_usage(
                            status="blocked",
                            latency_ms=latency_ms,
                            agent=agent_name,
                            model_name=candidate_model,
                            block_reason=reason,
                            error_code=error_code,
                        )
                        raise GeminiKeyBlockedError(reason) from exc

                    if not is_transient_gemini_error(exc):
                        latency_ms = int((time.monotonic() - started) * 1000)
                        await record_gemini_usage(
                            status="error",
                            latency_ms=latency_ms,
                            agent=agent_name,
                            model_name=candidate_model,
                            block_reason=reason,
                            error_code=error_code,
                        )
                        raise

                    has_more_attempts = (attempt < trials) or (model_idx < len(models) - 1)
                    if has_more_attempts:
                        delay = compute_exponential_backoff(attempt, base_delay, max_delay, exc)
                        next_model = (
                            candidate_model
                            if attempt < trials
                            else models[model_idx + 1]
                        )
                        logger.info(
                            "[GEN-TRACE] gemini busy backoff agent=%s model=%s attempt=%d/%d delay=%.2fs next_model=%s",
                            effective_agent,
                            candidate_model,
                            attempt,
                            trials,
                            delay,
                            next_model,
                        )
                        await _emit_llm_progress(
                            {
                                "provider": "gemini",
                                "phase": "retrying",
                                "agent": effective_agent,
                                "model": candidate_model,
                                "next_model": next_model,
                                "attempt": attempt,
                                "max_attempts": trials,
                                "delay_seconds": delay,
                                "reason": reason,
                            }
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
        finally:
            _active_model_override.reset(token)

    latency_ms = int((time.monotonic() - started) * 1000)
    assert last_exc is not None
    _, error_code, reason = classify_gemini_error(last_exc)
    await record_gemini_usage(
        status="error",
        latency_ms=latency_ms,
        agent=agent_name,
        model_name=last_model,
        block_reason=reason,
        error_code=error_code,
    )
    raise last_exc


# ── Groq-backed chat (used by the verification agent) ───────────────────────

_active_groq_model_override: ContextVar[Optional[str]] = ContextVar(
    "active_groq_model_override", default=None
)


def get_active_groq_model() -> str:
    """Return the active Groq model ID (override if set, else configured primary)."""
    override = _active_groq_model_override.get()
    if override:
        return override
    return get_settings().groq_agent_model


def _candidate_groq_models(preferred_model: Optional[str] = None) -> list[str]:
    settings = get_settings()
    candidates = [
        preferred_model,
        settings.groq_agent_model,
        *getattr(settings, "groq_fallback_models", []),
    ]
    ordered: list[str] = []
    for name in candidates:
        cleaned = (name or "").strip()
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)
    return ordered or ["qwen/qwen3.8-27b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]


def build_groq_chat_model(
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
):
    """Create a LangChain chat model configured for Groq."""
    settings = get_settings()
    effective_key = api_key or get_effective_groq_api_key(settings)
    if not effective_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")

    effective_model = model or get_active_groq_model()
    from langchain_groq import ChatGroq

    base_url = str(getattr(settings, "groq_base_url", "https://api.groq.com")).strip().rstrip("/")
    if base_url.lower().endswith("/openai/v1"):
        base_url = base_url[: -len("/openai/v1")]
    extra: dict = {}
    if "qwen" in effective_model.lower():
        extra["reasoning_effort"] = "none"
    elif "gpt-oss" in effective_model.lower():
        extra["reasoning_effort"] = "low"

    return ChatGroq(
        groq_api_key=effective_key,
        model_name=effective_model,
        base_url=base_url or "https://api.groq.com",
        temperature=temperature,
        max_tokens=max_tokens,
        max_retries=2,
        timeout=settings.groq_timeout_seconds,
        **extra,
    )


async def invoke_groq_chat(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    agent_name: Optional[str] = None,
) -> str:
    """
    Invoke Groq through LangChain with exponential backoff retries on busy/overloaded/429
    responses and fallback to alternate Groq models before failing.
    """
    from langchain_core.messages import HumanMessage, SystemMessage

    ctx = get_active_groq_context()
    if ctx is not None and ctx.source == "user_secret" and ctx.is_blocked:
        raise GroqKeyBlockedError(
            ctx.block_reason
            or "Your Groq API key is blocked or quota is exhausted. Update your API key in Secrets."
        )

    settings = get_settings()
    configure_langsmith_env(settings)
    preferred_model = ctx.model if ctx and ctx.model else None
    models = _candidate_groq_models(preferred_model)
    max_primary_trials = max(1, int(getattr(settings, "groq_max_retries", 4)))
    base_delay = max(0.0, float(getattr(settings, "groq_retry_base_delay_seconds", 1.5)))
    max_delay = max(base_delay, float(getattr(settings, "groq_retry_max_delay_seconds", 24.0)))
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt),
    ]
    effective_agent = agent_name or get_active_agent_name() or "groq_chat"

    started = time.monotonic()
    last_exc: Optional[Exception] = None
    last_model = models[0]

    for model_idx, candidate_model in enumerate(models):
        trials = max_primary_trials if model_idx == 0 else 2
        token = _active_groq_model_override.set(candidate_model)
        try:
            for attempt in range(1, trials + 1):
                last_model = candidate_model
                try:
                    await _emit_llm_progress(
                        {
                            "provider": "groq",
                            "phase": "fallback" if model_idx > 0 and attempt == 1 else "calling",
                            "agent": effective_agent,
                            "model": candidate_model,
                            "attempt": attempt,
                            "max_attempts": trials,
                        }
                    )
                    run_config = {
                        "run_name": f"groq:{effective_agent}",
                        "tags": ["groq", effective_agent],
                        "metadata": {
                            "agent": effective_agent,
                            "model": candidate_model,
                            "attempt": attempt,
                        },
                    }
                    groq_model = build_groq_chat_model(
                        temperature=temperature,
                        max_tokens=max_tokens,
                        model=candidate_model,
                    )
                    # Let invoke_groq_chat's async exponential backoff loop manage retries
                    # so SSE progress/retry notifications fire cleanly between attempts.
                    if hasattr(groq_model, "max_retries"):
                        try:
                            groq_model.max_retries = 0
                        except Exception:
                            pass
                    t_call = time.monotonic()
                    logger.info(
                        "[GEN-TRACE] groq invoke start agent=%s model=%s attempt=%d/%d prompt_chars=%d",
                        effective_agent,
                        candidate_model,
                        attempt,
                        trials,
                        len(system_prompt) + len(user_prompt),
                    )
                    response = await asyncio.wait_for(
                        _ainvoke_model(groq_model, messages, run_config),
                        timeout=float(getattr(settings, "groq_timeout_seconds", 30.0)) + 5.0,
                    )
                    logger.info(
                        "[GEN-TRACE] groq invoke ok agent=%s model=%s dt=%.2fs",
                        effective_agent,
                        candidate_model,
                        time.monotonic() - t_call,
                    )

                    latency_ms = int((time.monotonic() - started) * 1000)
                    if isinstance(response.content, str):
                        text = response.content
                    else:
                        text = "".join(
                            part.get("text", "")
                            for part in response.content
                            if isinstance(part, dict)
                        )

                    prompt_tokens, completion_tokens, total_tokens, estimated = (
                        extract_token_usage(response, f"{system_prompt}\n{user_prompt}", text)
                    )
                    await record_gemini_usage(
                        status="success",
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        latency_ms=latency_ms,
                        agent=agent_name,
                        model_name=candidate_model,
                        estimated=estimated,
                    )
                    return text
                except Exception as exc:
                    last_exc = exc
                    logger.warning(
                        "[GEN-TRACE] groq invoke err agent=%s model=%s attempt=%d dt=%.2fs err=%s",
                        effective_agent,
                        candidate_model,
                        attempt,
                        time.monotonic() - started,
                        str(exc)[:180],
                    )
                    transient = is_transient_groq_error(exc)
                    is_blocked, error_code, reason = classify_gemini_error(exc)

                    if is_blocked and not transient:
                        latency_ms = int((time.monotonic() - started) * 1000)
                        await record_gemini_usage(
                            status="blocked",
                            latency_ms=latency_ms,
                            agent=agent_name,
                            model_name=candidate_model,
                            block_reason=reason,
                            error_code=error_code,
                        )
                        raise GroqKeyBlockedError(reason) from exc

                    if not transient:
                        latency_ms = int((time.monotonic() - started) * 1000)
                        await record_gemini_usage(
                            status="error",
                            latency_ms=latency_ms,
                            agent=agent_name,
                            model_name=candidate_model,
                            block_reason=reason,
                            error_code=error_code,
                        )
                        raise

                    has_more_attempts = (attempt < trials) or (model_idx < len(models) - 1)
                    if has_more_attempts:
                        delay = compute_exponential_backoff(attempt, base_delay, max_delay, exc)
                        next_model = (
                            candidate_model
                            if attempt < trials
                            else models[model_idx + 1]
                        )
                        logger.info(
                            "[GEN-TRACE] groq busy backoff agent=%s model=%s attempt=%d/%d delay=%.2fs next_model=%s",
                            effective_agent,
                            candidate_model,
                            attempt,
                            trials,
                            delay,
                            next_model,
                        )
                        await _emit_llm_progress(
                            {
                                "provider": "groq",
                                "phase": "retrying",
                                "agent": effective_agent,
                                "model": candidate_model,
                                "next_model": next_model,
                                "attempt": attempt,
                                "max_attempts": trials,
                                "delay_seconds": delay,
                                "reason": reason,
                            }
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
        finally:
            _active_groq_model_override.reset(token)

    latency_ms = int((time.monotonic() - started) * 1000)
    assert last_exc is not None
    _, error_code, reason = classify_gemini_error(last_exc)
    await record_gemini_usage(
        status="error",
        latency_ms=latency_ms,
        agent=agent_name,
        model_name=last_model,
        block_reason=reason,
        error_code=error_code,
    )
    raise last_exc
