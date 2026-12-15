"""backend/tests/test_ats_mcp_pipeline.py — Tests for Agent 2 PDF compilation, ATS Engine MCP scoring, 5-step regeneration, and targeted Tavily search."""

from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import jd_resume_pipeline, llm, pipeline, verifier_agent
from app.core.config import Settings
from app.services import ats_mcp_service, github_mcp_service, secrets_service


@pytest.mark.parametrize(
    ("ats_score", "match_score", "expected_passed"),
    [
        (81, 76, True),
        (80, 76, False),   # ATS must be strictly > 80
        (81, 75, False),   # similarity must be strictly > 75
        (90, 60, False),
        (70, 90, False),
    ],
)
@pytest.mark.asyncio
async def test_ats_mcp_service_enforces_strict_thresholds_and_cleans_temp_pdf(
    monkeypatch, ats_score, match_score, expected_passed
):
    captured: dict = {}

    async def fake_mcp_call(arguments):
        captured["args"] = dict(arguments)
        captured["file_exists_during_call"] = os.path.exists(arguments["path"])
        return {
            "readinessScore": ats_score,
            "verdict": "strong" if expected_passed else "needs-work",
            "prioritizedFixes": ["Add quantified impact metrics"],
            "failedChecks": [
                {"id": "ats-v2.content.metrics", "fix": "Add numbers to bullets"}
            ],
            "job": {
                "jobMatchScore": match_score,
                "missingKeywords": ["Kubernetes"] if not expected_passed else [],
                "matchedKeywords": ["Python", "FastAPI"],
            },
        }

    monkeypatch.setattr(ats_mcp_service, "_call_ats_engine_mcp", fake_mcp_call)

    result = await ats_mcp_service.evaluate_resume_with_ats_mcp(
        pdf_bytes=b"%PDF-1.4 sample pdf",
        latex_source=r"\documentclass{article}\begin{document}Resume\end{document}",
        job_description="Looking for Python and FastAPI engineer with Kubernetes.",
    )

    assert captured["file_exists_during_call"] is True
    assert not os.path.exists(captured["args"]["path"])
    assert "Looking for Python" in captured["args"]["job_text"]
    assert result["mode"] == "ats_engine_mcp"
    assert result["ats_score"] == ats_score
    assert result["similarity_score"] == match_score
    assert result["passed"] is expected_passed


@pytest.mark.asyncio
async def test_pipeline_agent2_compiles_pdf_calls_mcp_and_regenerates_until_thresholds_pass(
    monkeypatch,
):
    valid_latex = r"""
\documentclass{article}
\begin{document}
\section{Experience}
Engineer at Acme
\end{document}
"""
    gen_calls = 0
    compile_calls = 0
    mcp_calls = 0

    async def fake_agent1(**_kwargs):
        nonlocal gen_calls
        gen_calls += 1
        return valid_latex

    async def fake_compile(_latex):
        nonlocal compile_calls
        compile_calls += 1
        return True, b"%PDF-1.4 compiled", ""

    async def fake_mcp(*, pdf_bytes, latex_source, job_description=""):
        nonlocal mcp_calls
        mcp_calls += 1
        assert pdf_bytes == b"%PDF-1.4 compiled"
        # Pass on the 3rd attempt (ATS > 80 and similarity > 75)
        if mcp_calls < 3:
            return {
                "passed": False,
                "score": 76,
                "ats_score": 76,
                "similarity_score": 70,
                "jd_match_score": 70,
                "experience_relevance_score": 70,
                "latex_valid": True,
                "issues": ["Missing Docker keyword"],
                "feedback": "Add Docker and increase ATS readiness.",
                "mode": "ats_engine_mcp",
            }
        return {
            "passed": True,
            "score": 86,
            "ats_score": 86,
            "similarity_score": 82,
            "jd_match_score": 82,
            "experience_relevance_score": 82,
            "latex_valid": True,
            "issues": [],
            "feedback": "Passed.",
            "mode": "ats_engine_mcp",
        }

    monkeypatch.setattr(pipeline, "_run_agent1", fake_agent1)
    monkeypatch.setattr(pipeline, "compile_latex_to_pdf", fake_compile)
    monkeypatch.setattr(pipeline, "evaluate_resume_with_ats_mcp", fake_mcp)
    monkeypatch.setattr(pipeline, "_save_to_db", AsyncMock())
    monkeypatch.setattr(verifier_agent, "has_effective_groq", lambda *_a, **_k: False)

    result = await pipeline.run_pipeline(
        job_role="Backend Engineer",
        company="Example",
        job_description="Build Python and Docker APIs.",
        profile={"full_name": "Jane Doe"},
        user_id="user-123",
        template_key="classic",
    )

    assert pipeline.MAX_ITER == 5
    assert gen_calls == 3
    assert mcp_calls == 3
    # Agent 2 compiled on each iteration, and finalize reused the 3rd compiled PDF
    assert compile_calls == 3
    assert result.iterations == 3
    assert result.verification_result["passed"] is True
    assert result.verification_result["ats_score"] == 86
    assert result.verification_result["similarity_score"] == 82
    assert result.pdf_success is True
    assert result.pdf_bytes == b"%PDF-1.4 compiled"


@pytest.mark.asyncio
async def test_jd_pipeline_caps_regeneration_at_five_steps(monkeypatch):
    valid_latex = r"""
\documentclass{article}
\begin{document}
\section{Experience}
Engineer at Acme
\end{document}
"""
    gen_calls = 0
    review_calls = 0

    async def fake_generate(**_kwargs):
        nonlocal gen_calls
        gen_calls += 1
        return valid_latex

    async def fake_compile(_latex):
        return True, b"%PDF-1.4 jd-resume", ""

    async def fake_mcp(*, pdf_bytes, latex_source, job_description=""):
        nonlocal review_calls
        review_calls += 1
        # Never crosses >80 ATS and >75 similarity -> stops after MAX_GEN_ITER (5)
        return {
            "passed": False,
            "score": 80,
            "ats_score": 80,
            "similarity_score": 74,
            "jd_match_score": 74,
            "experience_relevance_score": 74,
            "latex_valid": True,
            "issues": ["ATS score is 80, requires >80"],
            "feedback": "Boost ATS >80 and similarity >75.",
            "mode": "ats_engine_mcp",
        }

    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", AsyncMock(return_value="Company: Example."))
    monkeypatch.setattr(jd_resume_pipeline, "_summary_agent", AsyncMock(return_value="Python backend summary"))
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", AsyncMock(return_value=([], "skipped", "")))
    monkeypatch.setattr(jd_resume_pipeline, "_resume_generate_agent", fake_generate)
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", fake_compile)
    monkeypatch.setattr(jd_resume_pipeline, "evaluate_resume_with_ats_mcp", fake_mcp)
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "r1"}))
    monkeypatch.setattr(verifier_agent, "has_effective_groq", lambda *_a, **_k: False)

    result = await jd_resume_pipeline.run_jd_pipeline(
        job_role="Backend Engineer",
        company="Example",
        job_description="Python FastAPI Kubernetes backend systems.",
        profile={"full_name": "Jane Doe"},
        user_id="user-123",
        template_key="executive",
    )

    assert jd_resume_pipeline.MAX_GEN_ITER == 5
    assert gen_calls == 5
    assert review_calls == 5
    assert result.iterations == 5
    assert result.pdf_success is True
    assert result.pdf_bytes == b"%PDF-1.4 jd-resume"


@pytest.mark.asyncio
async def test_tavily_web_search_uses_specific_query_and_limits_context_window(monkeypatch):
    captured_init: dict = {}
    captured_invoke: dict = {}

    class FakeTavilySearch:
        def __init__(self, **kwargs):
            captured_init.update(kwargs)

        def invoke(self, payload):
            captured_invoke.update(payload)
            return {
                "answer": "A" * 1000,
                "results": [
                    {"title": "Engineering Stack " * 10, "content": "B" * 1000},
                    {"title": "Core Products", "content": "C" * 1000},
                    {"title": "Culture Extra", "content": "D" * 1000},
                ],
            }

    monkeypatch.setattr(
        jd_resume_pipeline,
        "settings",
        SimpleNamespace(has_tavily=True),
    )
    monkeypatch.setattr(jd_resume_pipeline, "TavilySearch", FakeTavilySearch)

    company_info = await jd_resume_pipeline._web_search_agent(
        job_role="ML Engineer",
        company="Stripe",
        job_description="Build ML fraud models.",
    )

    assert captured_init["max_results"] == 3
    assert captured_init["include_raw_content"] is False
    assert "Stripe" in captured_invoke["query"]
    assert "ML Engineer" in captured_invoke["query"]
    assert "tech stack" in captured_invoke["query"].lower()
    assert len(company_info) <= 750
    assert "Culture Extra" not in company_info


@pytest.mark.asyncio
async def test_github_mcp_retries_unauthenticated_on_401_and_never_crashes(monkeypatch):
    mcp_calls: list[str | None] = []

    async def fake_mcp_search(username, *, token=None):
        mcp_calls.append(token)
        if token is not None:
            raise RuntimeError("401 Bad credentials")
        return [
            {
                "name": "ml-rag-agent",
                "description": "LLM & PyTorch RAG pipeline",
                "language": "Python",
                "topics": ["llm", "pytorch"],
                "stargazers_count": 12,
                "html_url": f"https://github.com/{username}/ml-rag-agent",
                "fork": False,
            }
        ]

    monkeypatch.setattr(
        github_mcp_service,
        "get_settings",
        lambda: SimpleNamespace(has_github=True, github_access_token="expired-token"),
    )
    monkeypatch.setattr(github_mcp_service, "_call_github_mcp_search", fake_mcp_search)

    repos, status, error, source = await github_mcp_service.fetch_github_repos("rahulkate173")

    assert mcp_calls == ["expired-token", None]
    assert status == "completed"
    assert error == ""
    assert source == "github_mcp"
    assert repos[0]["name"] == "ml-rag-agent"

    # When both GitHub MCP and REST fail, fetch_github_repos returns gracefully without raising
    async def broken_mcp(_username, *, token=None):
        raise RuntimeError("MCP process unavailable")

    async def broken_rest(_username, *, token=None, client_cls=None):
        return [], 503, "GitHub unavailable"

    monkeypatch.setattr(github_mcp_service, "_call_github_mcp_search", broken_mcp)
    monkeypatch.setattr(github_mcp_service, "_fetch_via_rest", broken_rest)

    repos, status, error, source = await github_mcp_service.fetch_github_repos("rahulkate173")
    assert repos == []
    assert status == "failed"
    assert "GitHub unavailable" in error
    assert source == "none"


@pytest.mark.asyncio
async def test_summary_agent_strips_boilerplate_and_uses_compact_token_budget(monkeypatch):
    captured: dict = {}

    async def fake_invoke(system_prompt, user_prompt, *, temperature=0.2, max_tokens=1024, agent_name=None):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        captured["temperature"] = temperature
        captured["max_tokens"] = max_tokens
        return "Skills: Python, PyTorch, Transformers, FastAPI\nFocus: LLM fine-tuning, distributed inference\nProduct: Open-source AI model hub"

    monkeypatch.setattr(
        jd_resume_pipeline,
        "has_effective_gemini",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(jd_resume_pipeline, "invoke_chat", fake_invoke)

    long_jd = (
        "Build scalable LLM and VLM inference services with PyTorch and Transformers.\n"
        "Equal Opportunity Employer: we celebrate diversity.\n"
        "Benefits: 401k matching, health insurance, unlimited PTO.\n"
        + ("Work on distributed training and FastAPI APIs. " * 100)
    )
    result = await jd_resume_pipeline._summary_agent(
        company_info="X" * 900,
        company="Hugging Face",
        job_role="ML Engineer",
        job_description=long_jd,
    )

    assert "Skills:" in result
    assert captured["max_tokens"] == 160
    assert "Equal Opportunity" not in captured["user"]
    assert "401k matching" not in captured["user"]
    assert len(captured["user"]) <= 1650
    assert "Skills:" in captured["system"]
    assert "Focus:" in captured["system"]
    assert "Product:" in captured["system"]


def test_default_gemini_models_are_version_3_or_higher():
    settings = Settings(_env_file=None, debug=True)
    assert settings.gemini_model == "gemini-3.5-flash"
    assert settings.gemini_fallback_models == [
        "gemini-3.5-flash-lite",
        "gemini-3.0-flash",
        "gemini-3.6-flash",
    ]
    for model_name in [settings.gemini_model, *settings.gemini_fallback_models]:
        assert "2.5" not in model_name
        assert "gemini-3." in model_name


@pytest.mark.asyncio
async def test_invoke_chat_retries_503_with_wait_and_steps_down_to_lighter_model(
    monkeypatch,
):
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    seen_models: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            debug=True,
            gemini_api_key="AIzaSyTestKey123456",
            gemini_model="gemini-3.5-flash",
            gemini_fallback_models=["gemini-3.5-flash-lite", "gemini-3.0-flash"],
            gemini_max_retries=2,
            gemini_retry_base_delay_seconds=1.5,
        ),
    )

    def fake_build_chat_model(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None, model=None):
        active = model or llm.get_active_gemini_model()
        seen_models.append(active)

        def _invoke(_msgs):
            if active == "gemini-3.5-flash":
                raise RuntimeError(
                    "503 UNAVAILABLE. This model is currently experiencing high demand."
                )
            return AIMessage(
                content="fallback-ok",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

        return RunnableLambda(_invoke)

    monkeypatch.setattr(llm, "build_chat_model", fake_build_chat_model)

    recorded_statuses: list[tuple[str, str | None]] = []

    async def fake_record(**kwargs):
        recorded_statuses.append((kwargs["status"], kwargs.get("model_name")))

    monkeypatch.setattr(llm, "record_gemini_usage", fake_record)

    result = await llm.invoke_chat("sys", "user")

    assert result == "fallback-ok"
    # 2 attempts on primary gemini-3.5-flash, then stepped down to gemini-3.5-flash-lite
    assert seen_models == ["gemini-3.5-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
    assert sleeps == [1.5, 3.0]
    assert recorded_statuses == [("success", "gemini-3.5-flash-lite")]
    assert secrets_service.classify_gemini_error(RuntimeError("503 UNAVAILABLE"))[0] is False


@pytest.mark.asyncio
async def test_resume_generate_agent_falls_back_deterministically_on_persistent_503(
    monkeypatch,
):
    from app.services.latex_templates import get_template

    monkeypatch.setattr(
        jd_resume_pipeline,
        "has_effective_gemini",
        lambda *_args, **_kwargs: True,
    )

    async def always_503(*_args, **_kwargs):
        raise RuntimeError("503 UNAVAILABLE: high demand")

    monkeypatch.setattr(jd_resume_pipeline, "invoke_chat", always_503)

    latex = await jd_resume_pipeline._resume_generate_agent(
        job_role="ML Engineer",
        company="Hugging Face",
        summary="Skills: Python, PyTorch",
        profile={
            "full_name": "Jane Doe",
            "experience": [
                {"company": "Acme", "role": "ML Engineer", "bullets": ["Trained models"]}
            ],
            "projects": [],
        },
        github_repos=[],
        template_latex=get_template("executive"),
    )

    assert "Jane Doe" in latex
    assert "Trained models" in latex
    assert "{{" not in latex


@pytest.mark.asyncio
async def test_summary_agent_replaces_truncated_output_with_structured_fallback(monkeypatch):
    async def truncated_invoke(*_args, **_kwargs):
        return "Skills: Python,"

    monkeypatch.setattr(
        jd_resume_pipeline,
        "has_effective_gemini",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(jd_resume_pipeline, "invoke_chat", truncated_invoke)

    result = await jd_resume_pipeline._summary_agent(
        company_info="Company Summary: AI research startup",
        company="Concpt",
        job_role="ML Engineer",
        job_description="Looking for Python, PyTorch, and Transformers experience for LLM inference.",
    )

    assert "Skills:" in result
    assert "Focus:" in result
    assert "Product:" in result
    assert not result.endswith(",")


def test_route_jd_review_stops_stalled_fallback_loops():
    state = {
        "iterations": 2,
        "prev_similarity_score": 60,
        "review": {
            "passed": False,
            "ats_score": 100,
            "similarity_score": 60,
            "mode": "fallback",
        },
    }
    assert jd_resume_pipeline._route_jd_review(state) == "compile_pdf"

    # MCP mode continues up to MAX_GEN_ITER
    mcp_state = {
        **state,
        "review": {**state["review"], "mode": "ats_engine_mcp"},
    }
    assert jd_resume_pipeline._route_jd_review(mcp_state) == "generate"


def test_build_chat_model_disables_default_gemini3_thinking_overhead(monkeypatch):
    captured: dict = {}

    class FakeChatGoogle:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        "langchain_google_genai.ChatGoogleGenerativeAI",
        FakeChatGoogle,
    )
    monkeypatch.setattr(
        llm,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            debug=True,
            gemini_api_key="AIzaSyTestKey123456",
            gemini_model="gemini-3.5-flash",
        ),
    )

    llm.build_chat_model(max_tokens=160)
    assert captured["thinking_level"] == "minimal"
    assert captured["include_thoughts"] is False
    assert captured["max_output_tokens"] == 160


@pytest.mark.asyncio
async def test_invoke_chat_and_groq_exponential_backoff_and_progress_events(monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    sleeps: list[float] = []
    progress_events: list[dict] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(llm, "record_gemini_usage", AsyncMock())
    monkeypatch.setattr(
        llm,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            debug=True,
            gemini_api_key="AIzaSyTestKey123456",
            gemini_model="gemini-3.5-flash",
            gemini_fallback_models=["gemini-3.5-flash-lite"],
            gemini_max_retries=4,
            gemini_retry_base_delay_seconds=1.5,
            gemini_retry_max_delay_seconds=10.0,
            groq_api_key="gsk_TestKey123456",
            groq_agent_model="qwen/qwen3.8-27b",
            groq_fallback_models=["llama-3.3-70b-versatile"],
            groq_max_retries=3,
            groq_retry_base_delay_seconds=1.5,
            groq_retry_max_delay_seconds=10.0,
        ),
    )

    gemini_calls = 0

    def fake_gemini_builder(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None, model=None):
        def _invoke(_msgs):
            nonlocal gemini_calls
            gemini_calls += 1
            if gemini_calls <= 3:
                raise RuntimeError("Server is busy, please try again later")
            return AIMessage(content="gemini-recovered")

        return RunnableLambda(_invoke)

    monkeypatch.setattr(llm, "build_chat_model", fake_gemini_builder)

    with llm.use_llm_progress_callback(progress_events.append):
        res_gem = await llm.invoke_chat("sys", "user", agent_name="resume_generate_agent")

    assert res_gem == "gemini-recovered"
    # Exponential waits on primary model: 1.5s -> 3.0s -> 6.0s
    assert sleeps == [1.5, 3.0, 6.0]
    assert any(ev.get("phase") == "retrying" and ev.get("provider") == "gemini" for ev in progress_events)

    # Now verify Groq exponential backoff + fallback model step-down on 429/503 busy
    sleeps.clear()
    progress_events.clear()
    seen_groq_models: list[str] = []

    def fake_groq_builder(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None, model=None):
        active = model or llm.get_active_groq_model()
        seen_groq_models.append(active)

        def _invoke(_msgs):
            if active == "qwen/qwen3.8-27b":
                raise RuntimeError("429 Rate limit exceeded, server is busy")
            return AIMessage(content="groq-fallback-recovered")

        return RunnableLambda(_invoke)

    monkeypatch.setattr(llm, "build_groq_chat_model", fake_groq_builder)

    with llm.use_llm_progress_callback(progress_events.append):
        res_groq = await llm.invoke_groq_chat("sys", "user", agent_name="verifier_agent")

    assert res_groq == "groq-fallback-recovered"
    assert seen_groq_models == [
        "qwen/qwen3.8-27b",
        "qwen/qwen3.8-27b",
        "qwen/qwen3.8-27b",
        "llama-3.3-70b-versatile",
    ]
    # Exponential waits on primary model: 1.5s -> 3.0s -> 6.0s before switching to fallback
    assert sleeps == [1.5, 3.0, 6.0]
    assert any(ev.get("phase") == "retrying" and ev.get("provider") == "groq" for ev in progress_events)
    assert any(ev.get("phase") == "fallback" and ev.get("model") == "llama-3.3-70b-versatile" for ev in progress_events)
