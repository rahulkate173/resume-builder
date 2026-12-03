"""Shared LangChain integration for Gemini-backed agents."""

from __future__ import annotations

import time
from typing import Optional

from app.core.config import get_settings
from app.services.secrets_service import (
    GeminiKeyBlockedError,
    classify_gemini_error,
    extract_token_usage,
    get_active_gemini_context,
    get_effective_gemini_api_key,
    record_gemini_usage,
)


def build_chat_model(
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    api_key: Optional[str] = None,
):
    """Create a LangChain chat model configured for Gemini."""
    settings = get_settings()
    effective_key = api_key or get_effective_gemini_api_key(settings)
    if not effective_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=effective_key,
        temperature=temperature,
        max_output_tokens=max_tokens,
    )


async def invoke_chat(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    agent_name: Optional[str] = None,
) -> str:
    """Invoke Gemini through LangChain, track token/block observability, and return text."""
    from langchain_core.messages import HumanMessage, SystemMessage

    ctx = get_active_gemini_context()
    if ctx is not None and ctx.source == "user_secret" and ctx.is_blocked:
        raise GeminiKeyBlockedError(
            ctx.block_reason
            or "Your Gemini API key is blocked or free-tier quota is exhausted. Update your API key in Secrets."
        )

    started = time.monotonic()
    try:
        response = await build_chat_model(
            temperature=temperature,
            max_tokens=max_tokens,
        ).ainvoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
    except Exception as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        is_blocked, error_code, reason = classify_gemini_error(exc)
        await record_gemini_usage(
            status="blocked" if is_blocked else "error",
            latency_ms=latency_ms,
            agent=agent_name,
            block_reason=reason,
            error_code=error_code,
        )
        if is_blocked:
            raise GeminiKeyBlockedError(reason) from exc
        raise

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
        estimated=estimated,
    )
    return text
