import importlib
import os
from unittest.mock import AsyncMock, Mock

import pytest
from dotenv import main as dotenv_main
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langsmith import tracing_context
from langsmith.utils import tracing_is_enabled

from app.agents import jd_resume_pipeline, llm
from app.core.config import Settings
from app.core.langsmith import configure_langsmith_env


class _RecordingLangSmithClient:
    otel_exporter = None

    def __init__(self):
        self.created_runs = []
        self.updated_runs = []

    def create_run(self, **kwargs):
        self.created_runs.append(kwargs)

    def update_run(self, **kwargs):
        self.updated_runs.append(kwargs)


@pytest.mark.asyncio
async def test_dotenv_enables_langsmith_tracing_for_langchain_calls(
    monkeypatch, tmp_path
):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LANGSMITH_TRACING=true\nLANGSMITH_API_KEY=test-key\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        dotenv_main, "find_dotenv", Mock(return_value=str(env_file))
    )
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)

    import app

    importlib.reload(app)
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_API_KEY"] == "test-key"

    def fake_chat(messages):
        assert [message.content for message in messages] == [
            "system prompt",
            "user prompt",
        ]
        return AIMessage(content="trace-check")

    model = RunnableLambda(fake_chat)
    monkeypatch.setattr(llm, "build_chat_model", lambda **_kwargs: model)
    client = _RecordingLangSmithClient()

    with tracing_context(client=client, enabled=True):
        assert tracing_is_enabled() is True
        response = await llm.invoke_chat("system prompt", "user prompt")

    assert response == "trace-check"
    assert len(client.created_runs) == 1
    assert client.created_runs[0]["name"]
    assert len(client.updated_runs) == 1


def test_configure_langsmith_env_syncs_settings_to_environ(monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)

    s = Settings(
        _env_file=None,
        debug=True,
        langsmith_tracing=True,
        langsmith_api_key="ls_test_key_123",
        langsmith_project="resume-builder-ci",
    )
    active = configure_langsmith_env(s)
    assert active is True
    assert s.has_langsmith is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "true"
    assert os.environ["LANGSMITH_API_KEY"] == "ls_test_key_123"
    assert os.environ["LANGSMITH_PROJECT"] == "resume-builder-ci"


@pytest.mark.asyncio
async def test_langsmith_traces_full_jd_pipeline_and_groq_runs(monkeypatch):
    client = _RecordingLangSmithClient()

    monkeypatch.setattr(
        jd_resume_pipeline,
        "settings",
        Settings(_env_file=None, debug=True),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", AsyncMock(return_value="Stripe payments"))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_summary_agent",
        AsyncMock(return_value="Skills: Python, FastAPI\nFocus: APIs\nProduct: Stripe"),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", AsyncMock(return_value=([], "skipped", "")))
    monkeypatch.setattr(jd_resume_pipeline, "search_relevant_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "_load_cached_synced_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 91, "ats_score": 91, "similarity_score": 87, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "res-ls"}))

    with tracing_context(client=client, enabled=True):
        result = await jd_resume_pipeline.run_jd_pipeline(
            job_role="Backend Engineer",
            company="Stripe",
            job_description="Build Python FastAPI services.",
            profile={"full_name": "Jane Doe"},
            user_id="user-ls-1",
            template_key="executive",
        )

    assert result.success is True
    assert result.langsmith_run_id
    run_names = [r["name"] for r in client.created_runs]
    assert any("jd_resume_pipeline" in name for name in run_names)
    assert "load_skills_md" in run_names
    assert "gemini_main_resume_agent" in run_names
    assert "verifier_agent" in run_names

    # Verify Groq invoke_groq_chat also emits a traced run with groq tag
    groq_client = _RecordingLangSmithClient()
    groq_model = RunnableLambda(lambda _msgs: AIMessage(content='{"ok": true}'))
    monkeypatch.setattr(llm, "build_groq_chat_model", lambda **_k: groq_model)
    monkeypatch.setattr(llm, "record_gemini_usage", AsyncMock())

    with tracing_context(client=groq_client, enabled=True):
        groq_out = await llm.invoke_groq_chat("sys", "usr", agent_name="verifier_agent")

    assert groq_out == '{"ok": true}'
    assert len(groq_client.created_runs) == 1
    assert groq_client.created_runs[0]["name"] == "groq:verifier_agent"
    assert "groq" in (groq_client.created_runs[0].get("tags") or [])
