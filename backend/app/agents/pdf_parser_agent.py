"""
backend/app/agents/pdf_parser_agent.py

Small Groq-backed agent that converts raw PDF text (+ hyperlinks) extracted by
the Python PDF libraries (PyMuPDF / pdfplumber) into a **structured** profile
dict mapped to the :class:`app.models.profile.UserProfile` shape.

The deterministic Python parser (``resume_parser_service``) remains the source
of truth and the safety net. This agent only takes over when a Groq API key is
configured, and it always falls back to the deterministic parser on any error
(network failure, invalid JSON, model rejection, missing key, ...).

Notes on the model
------------------
The default ``GROQ_AGENT_MODEL`` is ``meta-llama/llama-prompt-guard-2-86m``,
which on Groq is a **prompt-guard classifier** rather than a generative chat
model. If Groq rejects it for chat/completion, the agent transparently falls
back to the deterministic parser. Switch to a generative Groq model
(e.g. ``llama-3.1-8b-instant``) via the ``GROQ_AGENT_MODEL`` env var if you
want the LLM to perform the structuring.

Uses ``langchain_groq.ChatGroq`` (OpenAI-compatible chat interface) — no raw
HTTP client needed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.llm import compute_exponential_backoff
from app.core.config import get_settings
from app.models.profile import UserProfile
from app.services.resume_parser_service import (
    normalize_parsed_profile,
    parse_resume_text_to_profile,
)
from app.services.secrets_service import get_active_groq_context, is_transient_groq_error

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*?(?=\{)", re.DOTALL | re.IGNORECASE)

_DEFAULT_MODEL = "meta-llama/llama-prompt-guard-2-86m"
_FALLBACK_GROQ_MODELS = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
)
_PROFILE_LIST_OR_STR_KEYS = (
    "full_name",
    "email",
    "phone",
    "location",
    "linkedin",
    "github",
    "linkedin_username",
    "github_username",
    "leetcode",
    "codeforces",
    "portfolio",
    "kaggle",
    "twitter",
    "custom_links",
    "professional_summary",
    "skills",
    "languages",
    "education",
    "experience",
    "projects",
    "certifications",
    "achievements",
)


@dataclass
class GroqPdfParseResult:
    parsed: dict[str, Any]
    blank_fields: list[str]
    source: str  # "groq:<model>" | "deterministic" | "deterministic-fallback"


def _normalize_groq_base_url(raw_url: Any) -> str:
    """Groq SDK appends /openai/v1 itself; normalize to origin URL."""
    cleaned = str(raw_url or "https://api.groq.com").strip().rstrip("/")
    if cleaned.lower().endswith("/openai/v1"):
        cleaned = cleaned[: -len("/openai/v1")]
    return cleaned or "https://api.groq.com"


class GroqPdfParserAgent:
    """Thin wrapper over langchain_groq.ChatGroq."""

    def __init__(self, settings=None):
        self.settings = settings or get_settings()
        ctx = get_active_groq_context() if settings is None else None
        self.api_key = (
            (ctx.api_key if ctx and ctx.api_key else None)
            or getattr(self.settings, "groq_api_key", None)
        )
        self.model = (
            (ctx.model if ctx and ctx.model else None)
            or getattr(self.settings, "groq_agent_model", _DEFAULT_MODEL)
        )
        self.base_url = _normalize_groq_base_url(
            getattr(self.settings, "groq_base_url", "https://api.groq.com")
        )
        self.timeout = float(getattr(self.settings, "groq_timeout_seconds", 30.0))

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def parse(self, text: str, links: list[str] | None = None) -> GroqPdfParseResult:
        """Parse resume text/links into a normalized profile dict.

        Uses Groq when configured; otherwise (or on any failure) falls back to
        the deterministic parser so the feature never breaks offline.
        """
        links = links or []
        if not self.enabled:
            return self._deterministic(text, links, source="deterministic")

        det_parsed, _ = parse_resume_text_to_profile(text, links=links)
        candidate_models = [self.model]
        for fb in _FALLBACK_GROQ_MODELS:
            if fb not in candidate_models:
                candidate_models.append(fb)

        max_trials = max(1, int(getattr(self.settings, "groq_max_retries", 4)))
        base_delay = max(0.0, float(getattr(self.settings, "groq_retry_base_delay_seconds", 1.5)))
        max_delay = max(base_delay, float(getattr(self.settings, "groq_retry_max_delay_seconds", 24.0)))

        for model_idx, model_name in enumerate(candidate_models):
            trials = max_trials if model_idx == 0 else 2
            for attempt in range(1, trials + 1):
                try:
                    raw = await self._call_groq(text, links, model_name=model_name)
                    data = _extract_json(raw)
                    merged = _merge_missing_fields(data or {}, det_parsed)
                    normalized, blank_fields = normalize_parsed_profile(merged)

                    # Validate against the UserProfile shape (best-effort; never blocks).
                    try:
                        UserProfile(user_id="", **normalized)
                    except Exception:
                        pass

                    return GroqPdfParseResult(normalized, blank_fields, source=f"groq:{model_name}")
                except Exception as exc:
                    logger.warning(
                        "Groq PDF parser failed with model %s (attempt %d/%d): %s",
                        model_name,
                        attempt,
                        trials,
                        exc,
                    )
                    msg = str(exc).lower()
                    if any(tok in msg for tok in ("401", "invalid api key", "api_key_invalid", "authentication")):
                        return self._deterministic(text, links, source="deterministic-fallback")
                    if is_transient_groq_error(exc) and attempt < trials and base_delay > 0:
                        delay = compute_exponential_backoff(attempt, base_delay, max_delay, exc)
                        await asyncio.sleep(delay)
                        continue
                    break

        return self._deterministic(text, links, source="deterministic-fallback")

    # ── internals ──────────────────────────────────────────────────────

    def _deterministic(self, text: str, links: list[str], source: str) -> GroqPdfParseResult:
        parsed, blank_fields = parse_resume_text_to_profile(text, links=links)
        return GroqPdfParseResult(parsed, blank_fields, source=source)

    async def _call_groq(
        self,
        text: str,
        links: list[str],
        *,
        model_name: str | None = None,
    ) -> str:
        from langchain_groq import ChatGroq

        target_model = model_name or self.model
        extra_kwargs: dict[str, Any] = {}
        if "qwen" in target_model.lower():
            extra_kwargs["model_kwargs"] = {
                "reasoning_effort": "none",
            }

        async def _invoke(with_extra: bool) -> str:
            kwargs: dict[str, Any] = {
                "groq_api_key": self.api_key,
                "model_name": target_model,
                "base_url": self.base_url,
                "temperature": 0.1,
                "max_tokens": 4096,
                "timeout": self.timeout,
            }
            if with_extra and extra_kwargs:
                kwargs.update(extra_kwargs)

            chat = ChatGroq(**kwargs)
            response = await chat.ainvoke(
                [
                    SystemMessage(content=_SYSTEM_PROMPT),
                    HumanMessage(content=_user_prompt(text, links)),
                ]
            )
            content = response.content
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict)
                )
            if not content or not str(content).strip():
                raise RuntimeError("Groq response content was empty")
            return str(content)

        try:
            return await _invoke(with_extra=True)
        except Exception as exc:
            if extra_kwargs and ("400" in str(exc) or "unexpected" in str(exc).lower()):
                return await _invoke(with_extra=False)
            raise


def _merge_missing_fields(primary: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    """Fill any blank scalar/list fields in *primary* from *fallback* without overwriting."""
    merged = dict(primary)
    for key in _PROFILE_LIST_OR_STR_KEYS:
        val = merged.get(key)
        fb = fallback.get(key)
        if not val and fb:
            merged[key] = fb
    return merged


def _extract_json(raw: str) -> dict[str, Any]:
    text = _THINK_BLOCK_RE.sub("", raw or "").strip()
    text = _UNCLOSED_THINK_RE.sub("", text).strip()

    # Prefer a fenced ```json block.
    m = _JSON_BLOCK_RE.search(text)
    if m:
        return json.loads(m.group(1))

    # Scan for valid JSON object(s) using JSONDecoder.raw_decode so prose/thinking
    # containing stray braces never breaks parsing.
    decoder = json.JSONDecoder()
    best_obj: dict[str, Any] | None = None
    for idx, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            if best_obj is None or len(obj) > len(best_obj):
                best_obj = obj
    if best_obj is not None:
        return best_obj

    raise ValueError("No JSON object found in Groq response")


_SYSTEM_PROMPT = """\
You are a careful resume parsing assistant. Convert the resume text (and any
hyperlinks found in the PDF) into a SINGLE JSON object that matches this
exact schema:

{
  "full_name": "<string>",
  "email": "<string>",
  "phone": "<string>",
  "location": "<string>",
  "linkedin": "<string>",
  "github": "<string>",
  "linkedin_username": "<string>",
  "github_username": "<string>",
  "leetcode": "<string>",
  "codeforces": "<string>",
  "portfolio": "<string>",
  "kaggle": "<string>",
  "twitter": "<string>",
  "custom_links": [{"label": "<string>", "url": "<string>"}],
  "professional_summary": "<string>",
  "skills": ["<string>", ...],
  "languages": ["<string>", ...],
  "education": [{"institution": "<string>", "degree": "<string>", "field": "<string>", "duration": "<string>", "gpa": "<string>", "bullets": ["<string>", ...]}],
  "experience": [{"company": "<string>", "role": "<string>", "duration": "<string>", "location": "<string>", "bullets": ["<string>", ...]}],
  "projects": [{"name": "<string>", "tech_stack": "<string>", "duration": "<string>", "bullets": ["<string>", ...], "link": "<string>"}],
  "certifications": [{"name": "<string>", "issuer": "<string>", "date": "<string>", "link": "<string>"}],
  "achievements": [{"title": "<string>", "description": "<string>"}]
}

Rules:
- Output ONLY the JSON object — no markdown fences, no explanation, no extra text.
- If a field is unknown, use "" or [].
- Keep company / institution / project names exact where visible.
- Split education / experience / projects into separate entries when multiple are present.
- Put each experience bullet as a separate string in "bullets".
"""


def _user_prompt(text: str, links: list[str]) -> str:
    links_block = "\n".join(f"- {l}" for l in links) if links else "(none)"
    return f"""\
Resume text:
\"\"\"{text}\"\"\"

Hyperlinks found in the PDF:
{links_block}

Return the structured JSON object now.
"""


async def parse_pdf_to_profile_with_groq(
    text: str,
    links: list[str] | None = None,
    *,
    settings=None,
) -> tuple[dict[str, Any], list[str], str]:
    """Convenience wrapper returning ``(parsed, blank_fields, source)``."""
    agent = GroqPdfParserAgent(settings=settings)
    result = await agent.parse(text, links)
    return result.parsed, result.blank_fields, result.source
