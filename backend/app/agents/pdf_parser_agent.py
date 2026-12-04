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

import json
import re
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import get_settings
from app.models.profile import UserProfile
from app.services.resume_parser_service import normalize_parsed_profile

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_BRACE_RE = re.compile(r"\{.*\}", re.DOTALL)

_DEFAULT_MODEL = "meta-llama/llama-prompt-guard-2-86m"


@dataclass
class GroqPdfParseResult:
    parsed: dict[str, Any]
    blank_fields: list[str]
    source: str  # "groq:<model>" | "deterministic" | "deterministic-fallback"


class GroqPdfParserAgent:
    """Thin wrapper over langchain_groq.ChatGroq."""

    def __init__(self, settings=None):
        self.settings = settings or get_settings()
        self.api_key = getattr(self.settings, "groq_api_key", None)
        self.model = getattr(self.settings, "groq_agent_model", _DEFAULT_MODEL)
        self.base_url = str(
            getattr(self.settings, "groq_base_url", "https://api.groq.com/openai/v1")
        ).rstrip("/")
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

        try:
            raw = await self._call_groq(text, links)
            data = _extract_json(raw)
            normalized, blank_fields = normalize_parsed_profile(data or {})

            # Validate against the UserProfile shape (best-effort; never blocks).
            try:
                UserProfile(user_id="", **normalized)
            except Exception:
                pass

            return GroqPdfParseResult(normalized, blank_fields, source=f"groq:{self.model}")
        except Exception:
            # Any failure (model not generative, network, bad JSON) -> deterministic.
            return self._deterministic(text, links, source="deterministic-fallback")

    # ── internals ──────────────────────────────────────────────────────

    def _deterministic(self, text: str, links: list[str], source: str) -> GroqPdfParseResult:
        from app.services.resume_parser_service import parse_resume_text_to_profile

        parsed, blank_fields = parse_resume_text_to_profile(text, links=links)
        return GroqPdfParseResult(parsed, blank_fields, source=source)

    async def _call_groq(self, text: str, links: list[str]) -> str:
        from langchain_groq import ChatGroq

        chat = ChatGroq(
            groq_api_key=self.api_key,
            model_name=self.model,
            base_url=self.base_url,
            temperature=0.1,
            max_tokens=2048,
            timeout=self.timeout,
        )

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


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    # Prefer a fenced ```json block.
    m = _JSON_BLOCK_RE.search(text)
    if m:
        return json.loads(m.group(1))
    # Fall back to the first {...} block.
    m = _BRACE_RE.search(text)
    if m:
        return json.loads(m.group(0))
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
