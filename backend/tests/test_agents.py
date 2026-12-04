"""backend/tests/test_agents.py — Mocked agent endpoint tests."""

import importlib.util
import pytest
from unittest.mock import AsyncMock, patch

_HAS_GROQ = importlib.util.find_spec("langchain_groq") is not None
requires_groq = pytest.mark.skipif(
    not _HAS_GROQ, reason="langchain-groq is not installed"
)


@pytest.mark.asyncio
async def test_rewrite_bullet_fallback(client, auth_headers):
    """Should succeed with deterministic fallback even without API key."""
    with patch("app.core.config.Settings.has_gemini", new=False):
        resp = await client.post(
            "/api/v1/agents/rewrite-bullet",
            json={
                "bullet": "Worked on backend services",
                "job_role": "Software Engineer",
            },
            headers=auth_headers,
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] in ("done", "failed")
    if body["status"] == "done":
        assert body["result"]["original"] == "Worked on backend services"


@pytest.mark.asyncio
async def test_ats_audit_fallback(client, auth_headers):
    latex = r"""
\documentclass{article}
\begin{document}
\section{Experience}
Software Engineer at ACME
\section{Education}
BS Computer Science
\section{Skills}
Python, FastAPI
\end{document}
"""
    resp = await client.post(
        "/api/v1/agents/ats-audit",
        json={"latex_source": latex, "job_description": "Python FastAPI developer role"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "result" in body
    assert body["result"]["score"] >= 0


@pytest.mark.asyncio
async def test_generate_summary_fallback(client, auth_headers):
    resp = await client.post(
        "/api/v1/agents/generate-summary",
        json={
            "job_role": "Senior Backend Engineer",
            "seniority": "senior",
            "profile_snapshot": {
                "full_name": "Jane Doe",
                "skills": ["Python", "FastAPI", "PostgreSQL"],
                "experience": [{"company": "Acme"}],
            },
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    if body["status"] == "done":
        assert len(body["result"]["summary"]) > 10


@pytest.mark.asyncio
async def test_tailor_to_jd_fallback(client, auth_headers):
    """Tailor requires a valid resume_id — create one first via profile."""
    # Update profile
    await client.put(
        "/api/v1/profiles/me",
        json={
            "full_name": "Test User",
            "skills": ["Python", "Docker"],
            "languages": ["Python", "Go"],
        },
        headers=auth_headers,
    )

    resp = await client.post(
        "/api/v1/agents/tailor-to-jd",
        json={
            "resume_id": "000000000000000000000000",
            "job_description": "We need a Python developer with Docker experience",
            "job_role": "Backend Engineer",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_models_status(client, auth_headers):
    resp = await client.get("/api/v1/agents/models", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert "agent1" in body
    assert body["agent2"]["provider"] == "Groq via LangChain (langchain_groq)"
    assert body["agent2"]["model"]
    assert "fallback" in body
    assert body["fallback"]["available"] is True


class _FakeGroqMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeGroqChat:
    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self._ainvoke = AsyncMock(return_value=_FakeGroqMessage(_GROQ_AUDIT_JSON))

    async def ainvoke(self, messages):
        return await self._ainvoke(messages)


_GROQ_AUDIT_JSON = (
    '{"score": 86, "section_scores": {"experience": 22, "education": 22, "skills": 21, '
    '"formatting": 21}, "warnings": [], "auto_fixes": [], "keyword_density": {"python": 3}, '
    '"missing_keywords": [], "passed": true}'
)


@pytest.mark.asyncio
@requires_groq
async def test_ats_audit_uses_groq_model_from_secret(client, auth_headers, monkeypatch):
    """ATS audit (Agent 2 / verification) routes through Groq with the user's selected model."""
    # Save a Groq secret so resolve_user_groq_context finds it in the DB.
    await client.put(
        "/api/v1/secrets/groq",
        headers=auth_headers,
        json={
            "api_key": "gsk_TestGroqKey1234567890",
            "label": "Groq Verifier Key",
            "model": "llama-3.1-8b-instant",
        },
    )

    fake_chat = _FakeGroqChat()
    captured_kwargs: dict = {}
    monkeypatch.setattr(
        "langchain_groq.ChatGroq",
        lambda *a, **k: captured_kwargs.update(k) or fake_chat,
    )

    latex = r"""
    \documentclass{article}
    \begin{document}
    \section{Experience}
    Software Engineer at ACME
    \section{Education}
    BS Computer Science
    \section{Skills}
    Python, FastAPI
    \end{document}
    """
    resp = await client.post(
        "/api/v1/agents/ats-audit",
        headers=auth_headers,
        json={"latex_source": latex, "job_description": "Python FastAPI developer role"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "done"
    assert body["result"]["passed"] is True
    assert body["result"]["score"] == 86

    # Confirm ChatGroq was constructed with the user's key and selected model.
    assert captured_kwargs["groq_api_key"] == "gsk_TestGroqKey1234567890"
    assert captured_kwargs["model_name"] == "llama-3.1-8b-instant"


@pytest.mark.asyncio
@requires_groq
async def test_ats_audit_groq_error_falls_back_to_deterministic(
    client, auth_headers, monkeypatch
):
    """When Groq fails, verification falls back to the deterministic ATS audit."""
    await client.put(
        "/api/v1/secrets/groq",
        headers=auth_headers,
        json={"api_key": "gsk_TestGroqKey1234567890"},
    )

    class _FailingGroqChat:
        def __init__(self, *args, **kwargs):
            pass

        async def ainvoke(self, messages):
            raise RuntimeError("Groq API is unreachable")

    monkeypatch.setattr(
        "langchain_groq.ChatGroq", lambda *a, **k: _FailingGroqChat()
    )

    latex = r"""
    \documentclass{article}
    \begin{document}
    \section{Experience}
    Software Engineer at ACME
    \end{document}
    """
    resp = await client.post(
        "/api/v1/agents/ats-audit",
        headers=auth_headers,
        json={"latex_source": latex, "job_description": "Python developer role"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "done"
    assert body["result"]["score"] >= 0


@pytest.mark.asyncio
async def test_ats_audit_no_groq_key_uses_deterministic(client, auth_headers):
    """Without any Groq key, verification uses the deterministic fallback."""
    # Ensure no Groq secret exists for the (fixed) test user, then disable the
    # server fallback key so no Groq key is effective anywhere.
    await client.delete("/api/v1/secrets/groq", headers=auth_headers)
    with patch("app.core.config.Settings.has_groq", new=False):
        latex = r"""
        \documentclass{article}
        \begin{document}
        \section{Experience}
        Software Engineer at ACME
        \section{Skills}
        Python, FastAPI
        \end{document}
        """
        resp = await client.post(
            "/api/v1/agents/ats-audit",
            headers=auth_headers,
            json={"latex_source": latex, "job_description": "Python developer role"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "done"
    assert body["result"]["score"] >= 0
    assert body["fallback_used"] is True
