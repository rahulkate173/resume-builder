"""
backend/tests/test_groq_pdf_parser.py

Tests for the small Groq PDF parsing agent (app/agents/pdf_parser_agent.py)
and its wiring into the /profiles/parse-resume endpoint.

All LLM calls are hermetically mocked — no network, no real Groq key required.
The deterministic PyMuPDF/pdfplumber parser remains the source of truth and
the safety net whenever Groq is unavailable or returns invalid output.
"""

from __future__ import annotations

import importlib.util
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

_HAS_GROQ = importlib.util.find_spec("langchain_groq") is not None
requires_groq = pytest.mark.skipif(
    not _HAS_GROQ, reason="langchain-groq is not installed"
)

from app.agents.pdf_parser_agent import (
    GroqPdfParserAgent,
    GroqPdfParseResult,
    _extract_json,
    parse_pdf_to_profile_with_groq,
)
from app.services.resume_parser_service import (
    parse_resume_text_to_profile,
    parse_resume_text_to_profile_ai,
    normalize_parsed_profile,
)

_SAMPLE_TEXT = """\
Rahul Kate
rahul@example.com | +91 9325484464 | Pune, India
https://github.com/rahulkate173 | https://www.linkedin.com/in/rahulkate
Technical Skills
Skills: Python, FastAPI, Docker
Languages: Python, TypeScript
Experience
Acme Corp | Software Engineer | Jan 2023 - Present
- Built scalable backend microservices
Projects
Resume Builder | Python, React
- Created deterministic PDF resume parser
"""

_GROQ_JSON = """\
{
  "full_name": "Rahul Kate",
  "email": "rahul@example.com",
  "phone": "+91 9325484464",
  "location": "Pune, India",
  "linkedin": "https://www.linkedin.com/in/rahulkate",
  "github": "https://github.com/rahulkate173",
  "linkedin_username": "rahulkate",
  "github_username": "rahulkate173",
  "leetcode": "",
  "codeforces": "",
  "portfolio": "",
  "kaggle": "",
  "twitter": "",
  "custom_links": [],
  "professional_summary": "",
  "skills": ["Python", "FastAPI", "Docker"],
  "languages": ["Python", "TypeScript"],
  "education": [],
  "experience": [{
    "company": "Acme Corp",
    "role": "Software Engineer",
    "duration": "Jan 2023 - Present",
    "location": "",
    "bullets": ["Built scalable backend microservices"]
  }],
  "projects": [{
    "name": "Resume Builder",
    "tech_stack": "Python, React",
    "duration": "",
    "bullets": ["Created deterministic PDF resume parser"],
    "link": ""
  }],
  "certifications": [],
  "achievements": []
}
"""


class _FakeMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeChatGroq:
    def __init__(self, *args, **kwargs):
        self.capture_kwargs = kwargs
        self._ainvoke = AsyncMock(return_value=_FakeMessage(_GROQ_JSON))

    async def ainvoke(self, messages):
        return await self._ainvoke(messages)


def _make_settings(groq_api_key: str | None = "test-groq-key") -> SimpleNamespace:
    return SimpleNamespace(
        groq_api_key=groq_api_key,
        groq_agent_model="meta-llama/llama-prompt-guard-2-86m",
        groq_base_url="https://api.groq.com/openai/v1",
        groq_timeout_seconds=30.0,
    )


# ── Agent: disabled / no key ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_agent_without_api_key_uses_deterministic_parser():
    agent = GroqPdfParserAgent(settings=_make_settings(groq_api_key=None))
    assert agent.enabled is False

    result = await agent.parse(_SAMPLE_TEXT, links=[])
    assert result.source == "deterministic"
    assert result.parsed["full_name"] == "Rahul Kate"
    assert "Python" in result.parsed["skills"]
    assert "Python" in result.parsed["languages"]
    assert len(result.parsed["experience"]) == 1
    assert result.blank_fields  # deterministic parser reports blank fields


# ── Agent: Groq returns valid JSON ────────────────────────────────────


@pytest.mark.asyncio
@requires_groq
async def test_agent_groq_valid_json_maps_to_profile(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(
        "langchain_groq.ChatGroq",
        lambda *a, **k: captured.setdefault("inst", _FakeChatGroq(*a, **k)),
    )

    agent = GroqPdfParserAgent(settings=_make_settings())
    result = await agent.parse(_SAMPLE_TEXT, links=["https://github.com/rahulkate173"])

    assert result.source == "groq:meta-llama/llama-prompt-guard-2-86m"
    assert result.parsed["full_name"] == "Rahul Kate"
    assert result.parsed["email"] == "rahul@example.com"
    assert result.parsed["github"] == "https://github.com/rahulkate173"
    assert result.parsed["linkedin"] == "https://www.linkedin.com/in/rahulkate"
    assert "Python" in result.parsed["skills"]
    assert "TypeScript" in result.parsed["languages"]
    assert len(result.parsed["experience"]) == 1
    assert result.parsed["experience"][0]["company"] == "Acme Corp"
    assert result.parsed["experience"][0]["role"] == "Software Engineer"
    assert result.parsed["projects"][0]["name"] == "Resume Builder"

    # Confirm ChatGroq was constructed with the configured key / model / normalized base URL.
    kw = captured["inst"].capture_kwargs
    assert kw["groq_api_key"] == "test-groq-key"
    assert kw["model_name"] == "meta-llama/llama-prompt-guard-2-86m"
    assert kw["base_url"] == "https://api.groq.com"


# ── Agent: Groq raises -> deterministic fallback ──────────────────────


@pytest.mark.asyncio
@requires_groq
async def test_agent_groq_error_falls_back_to_deterministic(monkeypatch):
    class _FailingChat:
        def __init__(self, *args, **kwargs):
            pass

        async def ainvoke(self, messages):
            raise RuntimeError("Groq API is unreachable")

    monkeypatch.setattr("langchain_groq.ChatGroq", lambda *a, **k: _FailingChat())

    agent = GroqPdfParserAgent(settings=_make_settings())
    result = await agent.parse(_SAMPLE_TEXT, links=[])

    assert result.source == "deterministic-fallback"
    assert result.parsed["full_name"] == "Rahul Kate"
    assert "Python" in result.parsed["skills"]


# ── Agent: Groq returns invalid JSON -> deterministic fallback ────────


@pytest.mark.asyncio
@requires_groq
async def test_agent_groq_bad_json_falls_back_to_deterministic(monkeypatch):
    class _BadJsonChat:
        def __init__(self, *args, **kwargs):
            pass

        async def ainvoke(self, messages):
            return _FakeMessage("not json at all {{{")

    monkeypatch.setattr("langchain_groq.ChatGroq", lambda *a, **k: _BadJsonChat())

    agent = GroqPdfParserAgent(settings=_make_settings())
    result = await agent.parse(_SAMPLE_TEXT, links=[])

    assert result.source == "deterministic-fallback"
    assert result.parsed["full_name"] == "Rahul Kate"


# ── _extract_json helpers ─────────────────────────────────────────────


def test_extract_json_fenced_block():
    data = _extract_json("Here is the result:\n```json\n{\"a\": 1}\n```")
    assert data == {"a": 1}


def test_extract_json_bare_block():
    data = _extract_json("some text {\"b\": 2} more text")
    assert data == {"b": 2}


def test_extract_json_no_block_raises():
    with pytest.raises(ValueError):
        _extract_json("no json here")


# ── Convenience wrapper ───────────────────────────────────────────────


@pytest.mark.asyncio
@requires_groq
async def test_parse_pdf_to_profile_with_groq_wrapper_returns_source(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(
        "langchain_groq.ChatGroq",
        lambda *a, **k: captured.setdefault("inst", _FakeChatGroq(*a, **k)),
    )

    parsed, blanks, source = await parse_pdf_to_profile_with_groq(
        _SAMPLE_TEXT, links=[], settings=_make_settings()
    )
    assert source == "groq:meta-llama/llama-prompt-guard-2-86m"
    assert parsed["full_name"] == "Rahul Kate"
    assert isinstance(blanks, list)


# ── normalize_parsed_profile integration ──────────────────────────────


def test_normalize_parsed_profile_uses_groq_shape():
    raw = {
        "full_name": "Jane Doe",
        "email": "jane@example.com",
        "skills": ["Python"],
        "languages": ["English"],
        "experience": [{"company": "Acme", "role": "Eng", "bullets": ["x"]}],
        "education": [],
        "projects": [],
        "certifications": [],
        "achievements": [],
    }
    normalized, blanks = normalize_parsed_profile(raw)
    assert normalized["full_name"] == "Jane Doe"
    assert normalized["email"] == "jane@example.com"
    assert normalized["skills"] == ["Python"]
    assert normalized["languages"] == ["English"]
    assert len(normalized["experience"]) == 1
    assert isinstance(blanks, list)


# ── Deterministic parser still works (regression) ─────────────────────


def test_deterministic_parser_regression():
    parsed, blanks = parse_resume_text_to_profile(_SAMPLE_TEXT, links=[])
    assert parsed["full_name"] == "Rahul Kate"
    assert parsed["github_username"] == "rahulkate173"
    assert parsed["linkedin_username"] == "rahulkate"
    assert "Python" in parsed["skills"]
    assert len(parsed["experience"]) == 1
    assert len(parsed["projects"]) == 1


# ── AI wrapper: prefer_groq=False stays deterministic ─────────────────


@pytest.mark.asyncio
async def test_ai_wrapper_prefer_groq_false_is_deterministic():
    parsed, blanks, source = await parse_resume_text_to_profile_ai(
        _SAMPLE_TEXT, links=[], prefer_groq=False
    )
    assert source == "deterministic"
    assert parsed["full_name"] == "Rahul Kate"


# ── Endpoint wiring ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_parse_resume_endpoint_default_is_deterministic(client, auth_headers):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), _SAMPLE_TEXT)
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume",
        headers=auth_headers,
        files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["parser"] == "deterministic"
    assert body["parsed"]["full_name"] == "Rahul Kate"


@pytest.mark.asyncio
async def test_parse_resume_endpoint_use_groq_without_key_returns_400(
    client, auth_headers, monkeypatch
):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), _SAMPLE_TEXT)
    pdf_bytes = doc.tobytes()
    doc.close()

    # No Groq key configured -> must reject use_groq=true with 400
    monkeypatch.setattr(
        "app.routers.profiles.get_settings",
        lambda: SimpleNamespace(groq_api_key=None),
    )

    resp = await client.post(
        "/api/v1/profiles/parse-resume?use_groq=true",
        headers=auth_headers,
        files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 400
    assert "GROQ_API_KEY" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_parse_resume_endpoint_use_groq_with_key_mocks_grok_path(
    client, auth_headers, monkeypatch
):
    # Make the router's settings think a Groq key is configured.
    fake_settings = SimpleNamespace(groq_api_key="test-groq-key")
    monkeypatch.setattr("app.routers.profiles.get_settings", lambda: fake_settings)

    # Patch the AI wrapper to return a Groq-shaped result without calling the LLM.
    async def _fake_ai(text, *, links=None, prefer_groq=True):
        return {
            "full_name": "Groq User",
            "email": "groq@example.com",
            "skills": ["Groq"],
            "languages": [],
            "experience": [],
            "education": [],
            "projects": [],
            "certifications": [],
            "achievements": [],
        }, [], "groq:meta-llama/llama-prompt-guard-2-86m"

    monkeypatch.setattr(
        "app.routers.profiles.parse_resume_text_to_profile_ai", _fake_ai
    )

    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), _SAMPLE_TEXT)
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume?use_groq=true&apply=false",
        headers=auth_headers,
        files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["parser"] == "groq:meta-llama/llama-prompt-guard-2-86m"
    assert body["parsed"]["full_name"] == "Groq User"
    assert body["parsed"]["email"] == "groq@example.com"


@pytest.mark.asyncio
@requires_groq
async def test_parse_resume_endpoint_uses_user_groq_secret_and_model(
    client, auth_headers, monkeypatch
):
    monkeypatch.setattr(
        "app.routers.profiles.get_settings",
        lambda: SimpleNamespace(groq_api_key=None),
    )

    secret_resp = await client.put(
        "/api/v1/secrets/groq",
        headers=auth_headers,
        json={
            "api_key": "gsk_user_secret_key_12345",
            "model": "llama-3.1-8b-instant",
        },
    )
    assert secret_resp.status_code == 200

    captured: dict = {}
    monkeypatch.setattr(
        "langchain_groq.ChatGroq",
        lambda *a, **k: captured.setdefault("inst", _FakeChatGroq(*a, **k)),
    )

    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), _SAMPLE_TEXT)
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume?use_groq=true",
        headers=auth_headers,
        files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["parser"] == "groq:llama-3.1-8b-instant"
    kw = captured["inst"].capture_kwargs
    assert kw["groq_api_key"] == "gsk_user_secret_key_12345"
    assert kw["model_name"] == "llama-3.1-8b-instant"


def test_extract_json_strips_think_tags_with_braces():
    raw = (
        "<think>Thinking about schema {full_name, education} before answering...</think>\n"
        '{"full_name": "Rahul Kate", "skills": ["Python"]}'
    )
    data = _extract_json(raw)
    assert data["full_name"] == "Rahul Kate"
    assert data["skills"] == ["Python"]


@pytest.mark.asyncio
@requires_groq
async def test_agent_falls_back_to_generative_groq_model_and_merges_missing(monkeypatch):
    seen_models: list[str] = []

    class _FallbackChat:
        def __init__(self, *args, **kwargs):
            self.model_name = kwargs.get("model_name", "")
            seen_models.append(self.model_name)

        async def ainvoke(self, messages):
            if self.model_name == "qwen/qwen3.8-27b":
                raise RuntimeError("model unavailable")
            # Return partial JSON missing skills & experience; deterministic parser should fill them
            return _FakeMessage('{"full_name": "Rahul Kate", "email": "rahul@example.com"}')

    monkeypatch.setattr("langchain_groq.ChatGroq", lambda *a, **k: _FallbackChat(*a, **k))

    settings = SimpleNamespace(
        groq_api_key="test-groq-key",
        groq_agent_model="qwen/qwen3.8-27b",
        groq_base_url="https://api.groq.com/openai/v1",
        groq_timeout_seconds=30.0,
    )
    agent = GroqPdfParserAgent(settings=settings)
    result = await agent.parse(_SAMPLE_TEXT, links=[])

    assert seen_models[0] == "qwen/qwen3.8-27b"
    assert result.source == "groq:llama-3.3-70b-versatile"
    assert result.parsed["full_name"] == "Rahul Kate"
    assert "Python" in result.parsed["skills"]
    assert len(result.parsed["experience"]) == 1
    assert len(result.parsed["projects"]) == 1


# ── /agents/models exposes groq_parser ────────────────────────────────


@pytest.mark.asyncio
async def test_agents_models_includes_groq_parser(client, auth_headers, monkeypatch):
    fake_settings = SimpleNamespace(
        groq_agent_model="meta-llama/llama-prompt-guard-2-86m",
        gemini_model="gemini-3.5-flash",
        has_groq=True,
    )
    monkeypatch.setattr("app.routers.agents.settings", fake_settings)
    resp = await client.get("/api/v1/agents/models", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert "groq_parser" in body
    assert body["groq_parser"]["available"] is True
    assert body["groq_parser"]["provider"] == "Groq (OpenAI-compatible endpoint)"
    assert body["groq_parser"]["model"] == "meta-llama/llama-prompt-guard-2-86m"
