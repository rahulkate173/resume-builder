"""
backend/tests/test_new_orchestration_pipeline.py
Tests for the new multi-agent orchestration pipeline:
- Skills.md (`resume.md`) loading & injection into Gemini main model
- Selected repos -> Groq distiller worker -> per-user SuperMemory
- Same Groq model acting as agent & invoking `@veriworkly/ats-engine-mcp` + other checks
- Gemini <-> Human in the LOOP (projects, experience, skills, feedback, new prompt)
- Verifier failure -> Human in the LOOP -> retry with new prompt
- `/api/v1/jd-resume/hitl/resume` SSE endpoint & cross-user isolation
"""

from __future__ import annotations

import base64
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from app.agents import jd_resume_pipeline, verifier_agent
from app.core.config import Settings, get_settings
from app.core.langsmith import load_resume_skills_md
from app.services import github_sync_service, supermemory_service
from app.services.latex_templates import get_template


async def _register_user(client, prefix: str = "orch") -> tuple[dict[str, str], dict]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"{prefix}_{suffix}",
            "email": f"{prefix}_{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    me = (await client.get("/api/v1/auth/me", headers=headers)).json()
    return headers, me


def test_skills_md_loads_and_contains_agent_rules():
    content = load_resume_skills_md()
    assert "Skills.md" in content
    assert "Strict Truthfulness" in content
    assert "ATS score > 80" in content
    assert "Human-in-the-Loop" in content


@pytest.mark.asyncio
async def test_gemini_main_receives_skills_md_tavily_feedback_and_new_prompt(monkeypatch):
    captured: dict = {}

    async def fake_invoke(system_prompt, user_prompt, *, temperature=0.2, max_tokens=1024, agent_name=None):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return json.dumps({
            "experience_bullets": [["Engineered FastAPI microservices with Redis caching"]],
            "project_bullets": [],
        })

    monkeypatch.setattr(
        jd_resume_pipeline,
        "has_effective_gemini",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(jd_resume_pipeline, "invoke_chat", fake_invoke)

    latex = await jd_resume_pipeline._resume_generate_agent(
        job_role="Backend Engineer",
        company="Stripe",
        summary="Skills: Python, FastAPI, Redis",
        profile={
            "full_name": "Jane Doe",
            "experience": [{"company": "Acme", "role": "SWE", "bullets": ["Built APIs"]}],
            "projects": [],
        },
        github_repos=[],
        template_latex=get_template("executive"),
        feedback="Add Redis keyword",
        skills_md=load_resume_skills_md(),
        company_info="Stripe operates global payment ledger APIs.",
        human_feedback="Keep bullets concise and technical.",
        user_prompt="Highlight distributed caching in FastAPI.",
        template_key="executive",
    )

    assert "Skills.md" in captured["system"]
    assert "Stripe operates global payment ledger APIs." in captured["user"]
    assert "Keep bullets concise and technical." in captured["user"]
    assert "Highlight distributed caching in FastAPI." in captured["user"]
    assert "Add Redis keyword" in captured["user"]
    assert "Engineered FastAPI microservices with Redis caching" in latex


@pytest.mark.asyncio
async def test_selected_repos_worker_distills_with_groq_into_per_user_supermemory(
    client, monkeypatch
):
    headers, user = await _register_user(client, "distill")
    uid = user["id"]

    await client.put(
        "/api/v1/secrets/groq",
        headers=headers,
        json={"api_key": "gsk_DistillWorkerKey1234", "model": "qwen/qwen3.8-27b"},
    )
    monkeypatch.setenv("SUPERMEMORY_API_KEY", "sm_worker_key_12345")
    get_settings.cache_clear()

    from app.core.database import get_db
    from app.core.secret_crypto import encrypt_secret

    await get_db().user_secrets.update_one(
        {"user_id": uid},
        {
            "$set": {
                "github_oauth_encrypted_token": encrypt_secret("gho_worker_token_1234"),
                "github_oauth_status": "active",
            }
        },
    )

    upserted: list[dict] = []

    class FakeResp:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params=None):
            if url.endswith("/user/repos"):
                return FakeResp(200, [
                    {
                        "name": "repo-selected",
                        "full_name": "dev/repo-selected",
                        "description": "Selected FastAPI service",
                        "html_url": "https://github.com/dev/repo-selected",
                        "language": "Python",
                        "topics": ["fastapi"],
                        "stargazers_count": 7,
                        "pushed_at": "2026-12-09T00:00:00Z",
                        "fork": False,
                        "archived": False,
                        "size": 100,
                    },
                    {
                        "name": "repo-unselected",
                        "full_name": "dev/repo-unselected",
                        "description": "Not selected",
                        "html_url": "https://github.com/dev/repo-unselected",
                        "language": "Go",
                        "pushed_at": "2026-12-08T00:00:00Z",
                        "fork": False,
                        "archived": False,
                        "size": 100,
                    },
                ])
            if url.endswith("/languages"):
                return FakeResp(200, {"Python": 5000})
            if url.endswith("/contents/README.md"):
                readme = "FastAPI microservice with Redis and LangGraph orchestration."
                return FakeResp(200, {"content": base64.b64encode(readme.encode()).decode()})
            return FakeResp(404, {})

        async def post(self, url, json=None):
            if url.endswith("/v3/documents"):
                upserted.append(json)
                return FakeResp(200, {"id": "sm-doc-1"})
            return FakeResp(404, {})

    groq_prompts: list[str] = []

    class FakeGroqDistiller:
        def __init__(self, **_kwargs):
            pass

        async def ainvoke(self, messages, config=None):
            groq_prompts.append(messages[1].content)
            return AIMessage(
                content=json.dumps({
                    "summary": "FastAPI microservice implementing LangGraph multi-agent orchestration with Redis caching.",
                    "skills": ["Python", "FastAPI", "LangGraph", "Redis"],
                })
            )

    monkeypatch.setattr("langchain_groq.ChatGroq", lambda *a, **k: FakeGroqDistiller())
    monkeypatch.setattr(github_sync_service.httpx, "AsyncClient", FakeHttpClient)
    monkeypatch.setattr(supermemory_service.httpx, "AsyncClient", FakeHttpClient)

    result = await github_sync_service.sync_selected_repos_to_memory(
        uid,
        [{"full_name": "dev/repo-selected", "name": "repo-selected"}],
        client_cls=FakeHttpClient,
        supermemory_client_cls=FakeHttpClient,
    )

    assert result["synced"] == 1
    assert result["supermemory_upserted"] == 1
    assert len(groq_prompts) == 1
    assert "dev/repo-selected" in groq_prompts[0]
    assert len(upserted) == 1
    assert upserted[0]["containerTags"] == [f"user:{uid}", "github_repo"]
    assert "LangGraph multi-agent orchestration" in upserted[0]["content"]


@pytest.mark.asyncio
async def test_groq_verifier_agent_invokes_mcp_tool_and_runs_other_checks(client, monkeypatch):
    headers, user = await _register_user(client, "verifier")
    uid = user["id"]

    await client.put(
        "/api/v1/secrets/groq",
        headers=headers,
        json={"api_key": "gsk_VerifierAgentKey1234", "model": "qwen/qwen3.8-27b"},
    )

    bound_tool_names: list[str] = []
    mcp_calls: list[dict] = []

    class FakeBoundGroq:
        def __init__(self):
            self.turn = 0

        async def ainvoke(self, messages, config=None):
            self.turn += 1
            if self.turn == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call-mcp-1",
                            "name": "ats_engine_mcp_check",
                            "args": {"focus_note": "Check ATS and JD match"},
                        }
                    ],
                )
            return AIMessage(
                content=json.dumps({
                    "content_passed": True,
                    "content_issues": [],
                    "feedback": "ATS MCP check and structural checks look solid.",
                }),
                usage_metadata={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
            )

    class FakeGroqModel:
        def bind_tools(self, tools):
            bound_tool_names.extend(t.name for t in tools)
            return FakeBoundGroq()

    async def fake_compile(_latex):
        return True, b"%PDF-1.4 verified", ""

    async def fake_mcp(*, pdf_bytes, latex_source, job_description=""):
        mcp_calls.append({"pdf": pdf_bytes, "jd": job_description})
        return {
            "passed": True,
            "score": 89,
            "ats_score": 89,
            "similarity_score": 83,
            "jd_match_score": 83,
            "experience_relevance_score": 83,
            "issues": [],
            "feedback": "Passed ATS Engine MCP check (ATS: 89/100, Similarity: 83/100).",
            "mode": "ats_engine_mcp",
        }

    monkeypatch.setattr(verifier_agent, "build_groq_chat_model", lambda **_k: FakeGroqModel())

    latex = r"""
\documentclass{article}
\begin{document}
Jane Doe
\section{Experience}
Engineered FastAPI services.
\section{Skills}
Python, FastAPI
\end{document}
"""
    review, pdf_ok, pdf_bytes, pdf_err = await verifier_agent.verify_resume_with_groq_agent(
        latex_source=latex,
        job_description="Senior Python FastAPI Engineer",
        profile={"full_name": "Jane Doe"},
        user_id=uid,
        compile_fn=fake_compile,
        ats_eval_fn=fake_mcp,
    )

    assert "ats_engine_mcp_check" in bound_tool_names
    assert "other_resume_quality_checks" in bound_tool_names
    assert len(mcp_calls) == 1
    assert review["groq_agent_used"] is True
    assert review["mcp_invoked_by_groq"] is True
    assert review["passed"] is True
    assert review["ats_score"] == 89
    assert pdf_ok is True
    assert pdf_bytes == b"%PDF-1.4 verified"
    assert pdf_err == ""

    # Unfilled placeholder triggers deterministic 'other checks' failure even when MCP passes
    bad_latex = latex + "\n{{UNFILLED_TOKEN}}\n"
    review_bad, _, _, _ = await verifier_agent.verify_resume_with_groq_agent(
        latex_source=bad_latex,
        job_description="Senior Python FastAPI Engineer",
        profile={"full_name": "Jane Doe"},
        user_id=uid,
        compile_fn=fake_compile,
        ats_eval_fn=fake_mcp,
    )
    assert review_bad["passed"] is False
    assert review_bad["other_checks"]["placeholders_clean"] is False
    assert any("UNFILLED_TOKEN" in i for i in review_bad["issues"])


@pytest.mark.asyncio
async def test_hitl_feedback_prompt_loop_and_verifier_failure_recovery(monkeypatch):
    gen_prompts: list[dict] = []
    review_attempt = 0

    async def fake_generate(**kwargs):
        gen_prompts.append({
            "user_prompt": kwargs.get("user_prompt", ""),
            "human_feedback": kwargs.get("human_feedback", ""),
            "template_key": kwargs.get("template_key", "executive"),
            "skills": kwargs["profile"].get("skills", []),
            "experience": kwargs["profile"].get("experience", []),
            "github_repos": [r.get("name") for r in (kwargs.get("github_repos") or [])],
        })
        return jd_resume_pipeline._deterministic_fill(
            get_template(kwargs.get("template_key", "executive")),
            jd_resume_pipeline._profile_with_github_projects(
                kwargs["profile"], kwargs["github_repos"], max_projects=kwargs["max_projects"]
            ),
            kwargs["job_role"],
            kwargs["company"],
        )

    async def fake_mcp(*, pdf_bytes, latex_source, job_description=""):
        nonlocal review_attempt
        review_attempt += 1
        # Fail on first verification (low ATS score) -> Verifier -> Human in the LOOP recovery!
        if review_attempt == 1:
            return {
                "passed": False,
                "score": 68,
                "ats_score": 68,
                "similarity_score": 62,
                "issues": ["Missing Kubernetes keyword"],
                "feedback": "ATS 68/100 too low; add Kubernetes details.",
                "mode": "ats_engine_mcp",
            }
        return {
            "passed": True,
            "score": 92,
            "ats_score": 92,
            "similarity_score": 88,
            "issues": [],
            "feedback": "Passed ATS Engine MCP.",
            "mode": "ats_engine_mcp",
        }

    repo_a = {
        "name": "api-gateway",
        "full_name": "u/api-gateway",
        "url": "https://github.com/u/api-gateway",
        "description": "FastAPI gateway",
        "language": "Python",
        "skills": ["Python", "FastAPI"],
        "supermemory_score": 0.9,
        "has_readme": True,
        "stars": 5,
    }
    repo_b = {
        "name": "k8s-autoscaler",
        "full_name": "u/k8s-autoscaler",
        "url": "https://github.com/u/k8s-autoscaler",
        "description": "Kubernetes cluster autoscaler",
        "language": "Python",
        "skills": ["Python", "Kubernetes", "Docker"],
        "supermemory_score": 0.85,
        "has_readme": True,
        "stars": 8,
    }

    async def fake_sm_search(user_id, query, limit=8):
        if "kubernetes" in query.lower() or "k8s" in query.lower():
            return [repo_b, repo_a]
        return [repo_a, repo_b]

    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", AsyncMock(return_value="Acme Cloud"))
    monkeypatch.setattr(jd_resume_pipeline, "_summary_agent", AsyncMock(return_value="Skills: Python, Kubernetes\nFocus: Backend\nProduct: Cloud"))
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", AsyncMock(return_value=([], "skipped", "")))
    monkeypatch.setattr(jd_resume_pipeline, "search_relevant_repos", fake_sm_search)
    monkeypatch.setattr(jd_resume_pipeline, "_load_cached_synced_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "_resume_generate_agent", fake_generate)
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(jd_resume_pipeline, "evaluate_resume_with_ats_mcp", fake_mcp)
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "res-hitl-loop"}))

    thread_id = f"test-thread-{uuid.uuid4().hex[:8]}"

    # 1) Start with enable_hitl_interrupts=True -> Gemini generates sample resume FIRST, then pauses in Human in the LOOP (`sample_review`)!
    step1 = await jd_resume_pipeline.run_jd_pipeline(
        job_role="Platform Engineer",
        company="Acme",
        job_description="Python and Kubernetes cloud platform.",
        profile={
            "full_name": "Jane Doe",
            "skills": ["Python", "Docker"],
            "experience": [
                {"company": "OldCo", "role": "Engineer", "bullets": ["Built APIs"]},
                {"company": "CloudCo", "role": "SRE", "bullets": ["Managed clusters"]},
            ],
            "projects": [],
        },
        user_id="u-hitl-loop",
        template_key="executive",
        enable_hitl_interrupts=True,
        max_auto_retries=1,
        thread_id=thread_id,
    )
    assert step1.needs_human_review is True
    assert step1.hitl_payload["stage"] == "sample_review"
    assert "\\documentclass" in step1.hitl_payload["latex_source"]
    assert step1.hitl_payload["evals"]["editor_eval"]["can_open_in_editor"] is True
    assert "jd_match_eval" in step1.hitl_payload["evals"]
    assert "try_different_template" in step1.hitl_payload["options"]
    assert "search_different_github_repo" in step1.hitl_payload["options"]
    assert len(step1.hitl_payload["plan"]["work_experience"]) == 2
    assert len(gen_prompts) == 1

    # 2) Human reviews sample, gives feedback + new prompt (`approved=False`) -> Gemini regenerates updated sample & returns to `sample_review`
    step2 = await jd_resume_pipeline.resume_jd_pipeline(
        thread_id=thread_id,
        user_id="u-hitl-loop",
        resume_payload={
            "approved": False,
            "human_feedback": "Drop OldCo, keep CloudCo",
            "user_prompt": "Focus on SRE automation",
            "selected_experience": [
                {"company": "CloudCo", "role": "SRE", "bullets": ["Managed clusters"]}
            ],
            "selected_skills": ["Python", "Docker", "Kubernetes"],
        },
    )
    assert step2.needs_human_review is True
    assert step2.hitl_payload["stage"] == "sample_review"
    assert "CloudCo" in step2.hitl_payload["latex_source"]
    assert "OldCo" not in step2.hitl_payload["latex_source"]
    assert gen_prompts[1]["user_prompt"] == "Focus on SRE automation"
    assert gen_prompts[1]["skills"] == ["Python", "Docker", "Kubernetes"]

    # 3) Human likes the sample (`approved=True`) -> goes directly to Groq Verifier Agent -> Verifier fails (low ATS 68/100) -> returns to Human in the LOOP (`verification_failed`) with options!
    step3 = await jd_resume_pipeline.resume_jd_pipeline(
        thread_id=thread_id,
        user_id="u-hitl-loop",
        resume_payload={"approved": True},
    )
    assert step3.needs_human_review is True
    assert step3.hitl_payload["stage"] == "verification_failed"
    assert step3.hitl_payload["review"]["ats_score"] == 68
    assert step3.hitl_payload["options"]["try_different_template"]["current"] == "executive"
    assert step3.hitl_payload["options"]["search_different_github_repo"]["supports_repo_search_query"] is True

    # 4) User picks a different template ('modern'), searches a different GitHub repo ('kubernetes'), and gives new prompt -> Gemini regenerates -> Verifier passes (92/100) + Editor check passes!
    step4 = await jd_resume_pipeline.resume_jd_pipeline(
        thread_id=thread_id,
        user_id="u-hitl-loop",
        resume_payload={
            "approved": True,
            "template_key": "modern",
            "repo_search_query": "kubernetes",
            "max_projects": 1,
            "human_feedback": "Verified Kubernetes cluster details",
            "user_prompt": "Emphasize Kubernetes scaling in CloudCo bullet",
        },
    )
    assert step4.needs_human_review is False
    assert step4.review_score == 92
    assert step4.resume_id == "res-hitl-loop"
    assert step4.can_open_in_editor is True
    assert step4.template_key == "modern"
    assert gen_prompts[2]["template_key"] == "modern"
    assert gen_prompts[2]["github_repos"] == ["k8s-autoscaler"]
    assert gen_prompts[2]["user_prompt"] == "Emphasize Kubernetes scaling in CloudCo bullet"
    assert "CloudCo" in step4.final_latex
    assert "OldCo" not in step4.final_latex


@pytest.mark.asyncio
async def test_hitl_resume_sse_endpoint_and_user_isolation(client, monkeypatch):
    headers_a, _ = await _register_user(client, "hitla")
    headers_b, _ = await _register_user(client, "hitlb")

    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", AsyncMock(return_value="Acme AI"))
    monkeypatch.setattr(jd_resume_pipeline, "_summary_agent", AsyncMock(return_value="Skills: Python\nFocus: APIs\nProduct: Acme"))
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", AsyncMock(return_value=([], "skipped", "")))
    monkeypatch.setattr(jd_resume_pipeline, "search_relevant_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "_load_cached_synced_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 90, "ats_score": 90, "similarity_score": 86, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )

    gen_resp = await client.post(
        "/api/v1/jd-resume/generate",
        headers=headers_a,
        json={
            "job_role": "Backend Engineer",
            "company": "Acme",
            "job_description": "Build distributed Python FastAPI services.",
            "enable_hitl": True,
        },
    )
    assert gen_resp.status_code == 200
    events = [
        json.loads(line[6:])
        for line in gen_resp.text.splitlines()
        if line.startswith("data: ")
    ]
    hitl_event = next(e for e in events if e.get("type") == "hitl_required")
    thread_id = hitl_event["thread_id"]
    assert thread_id
    assert hitl_event["hitl_payload"]["stage"] == "sample_review"
    assert "\\documentclass" in hitl_event["hitl_payload"]["latex_source"]
    assert hitl_event["hitl_payload"]["evals"]["editor_eval"]["can_open_in_editor"] is True

    # User B cannot resume User A's HITL thread
    forbidden = await client.post(
        "/api/v1/jd-resume/hitl/resume",
        headers=headers_b,
        json={"thread_id": thread_id, "approved": True},
    )
    assert forbidden.status_code == 403

    # User A resumes with custom prompt and selected skills
    resume_resp = await client.post(
        "/api/v1/jd-resume/hitl/resume",
        headers=headers_a,
        json={
            "thread_id": thread_id,
            "approved": True,
            "human_feedback": "Looks accurate",
            "user_prompt": "Focus on FastAPI throughput",
            "selected_skills": ["Python", "FastAPI", "MongoDB"],
        },
    )
    assert resume_resp.status_code == 200
    res_events = [
        json.loads(line[6:])
        for line in resume_resp.text.splitlines()
        if line.startswith("data: ")
    ]
    done_event = res_events[-1]
    assert done_event["type"] == "done"
    assert done_event["resume_id"]
    assert done_event["review_score"] == 90
    assert done_event["can_open_in_editor"] is True
    assert done_event["evals"]["ats_eval"]["ats_score"] == 90


@pytest.mark.asyncio
async def test_profile_linkedin_github_triggers_background_sync_to_supermemory(client, monkeypatch):
    headers, user = await _register_user(client, "profsync")
    uid = user["id"]

    monkeypatch.setenv("SUPERMEMORY_API_KEY", "sm_prof_sync_1234")
    get_settings.cache_clear()

    upserted: list[dict] = []

    class FakeResp:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params=None):
            if url == "https://api.github.com/users/rahuldev/repos":
                return FakeResp(200, [
                    {
                        "name": "agent-orchestrator",
                        "full_name": "rahuldev/agent-orchestrator",
                        "description": "Multi-agent resume orchestrator",
                        "html_url": "https://github.com/rahuldev/agent-orchestrator",
                        "language": "Python",
                        "topics": ["langgraph", "supermemory"],
                        "stargazers_count": 11,
                        "pushed_at": "2026-12-10T00:00:00Z",
                        "fork": False,
                        "archived": False,
                        "size": 150,
                    }
                ])
            if url.endswith("/languages"):
                return FakeResp(200, {"Python": 8000})
            if url.endswith("/contents/README.md"):
                readme = "LangGraph multi-agent orchestrator with SuperMemory."
                return FakeResp(200, {"content": base64.b64encode(readme.encode()).decode()})
            return FakeResp(404, {})

        async def post(self, url, json=None):
            if url.endswith("/v3/documents"):
                upserted.append(json)
                return FakeResp(200, {"id": "sm-prof-1"})
            return FakeResp(404, {})

    monkeypatch.setattr(github_sync_service.httpx, "AsyncClient", FakeHttpClient)
    monkeypatch.setattr(supermemory_service.httpx, "AsyncClient", FakeHttpClient)

    resp = await client.put(
        "/api/v1/profiles/me",
        headers=headers,
        json={
            "full_name": "Rahul Dev",
            "linkedin": "https://www.linkedin.com/in/rahul-dev",
            "github": "https://github.com/rahuldev",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["github_username"] == "rahuldev"
    assert resp.json()["linkedin_username"] == "rahul-dev"
    assert len(upserted) == 1
    assert upserted[0]["containerTags"] == [f"user:{uid}", "github_repo"]


@pytest.mark.asyncio
async def test_agent_select_template_and_gemini_full_latex_generation_with_tavily_query(monkeypatch):
    captured: dict = {}

    async def fake_invoke(system_prompt, user_prompt, *, temperature=0.2, max_tokens=1024, agent_name=None):
        if "Pick the best LaTeX resume template key" in system_prompt:
            return json.dumps({"template_key": "modern", "rationale": "AI engineering role fits modern minimal."})
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        # Gemini returns complete LaTeX directly conforming to the template
        return (
            r"\documentclass[10pt,letterpaper]{article}"
            "\n\\begin{document}\n"
            "Jane Doe\n"
            r"\section{Experience}" "\n"
            "Engineered Python FastAPI microservices for Stripe payments.\n"
            r"\section{Skills}" "\n"
            "Python, FastAPI, Docker\n"
            r"\end{document}"
        )

    tavily_queries: list[str] = []

    class FakeTavily:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, payload):
            tavily_queries.append(payload["query"])
            return {
                "answer": "Stripe looks for Backend Engineers skilled in Python, Go, and distributed ledger reliability.",
                "results": [],
            }

    monkeypatch.setattr(jd_resume_pipeline, "settings", SimpleNamespace(has_tavily=True, has_gemini=True, gemini_api_key="test"))
    monkeypatch.setattr(jd_resume_pipeline, "TavilySearch", FakeTavily)
    monkeypatch.setattr(jd_resume_pipeline, "has_effective_gemini", lambda *_a, **_k: True)
    monkeypatch.setattr(jd_resume_pipeline, "invoke_chat", fake_invoke)
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", AsyncMock(return_value=([], "skipped", "")))
    monkeypatch.setattr(jd_resume_pipeline, "search_relevant_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "_load_cached_synced_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 91, "ats_score": 91, "similarity_score": 88, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "res-auto-tpl"}))

    res = await jd_resume_pipeline.run_jd_pipeline(
        job_role="Backend Engineer",
        company="Stripe",
        company_url="https://stripe.com",
        job_description="Build distributed Python and FastAPI payment services.",
        profile={"full_name": "Jane Doe", "skills": ["Python", "FastAPI"]},
        user_id="u-auto",
        template_key="auto",
    )
    assert res.success is True
    assert res.template_key == "modern"
    assert res.template_selection_mode == "agent_select"
    assert res.can_open_in_editor is True
    assert "hiring requirements skills expectations" in tavily_queries[0]
    assert "Selected LaTeX Template Structure (modern)" in captured["user"]
    assert "Engineered Python FastAPI microservices for Stripe payments." in res.final_latex


def test_build_groq_chat_model_passes_reasoning_effort_explicitly(monkeypatch):
    from app.agents import llm as llm_mod

    monkeypatch.setattr(
        llm_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            debug=True,
            groq_api_key="gsk_test_key_1234567890",
            groq_agent_model="qwen/qwen3.8-27b",
        ),
    )
    model = llm_mod.build_groq_chat_model(temperature=0.0, max_tokens=256)
    assert model.model_name == "qwen/qwen3.8-27b"
    assert model.reasoning_effort == "none"
    assert model.max_retries == 2
    assert "reasoning_effort" not in (model.model_kwargs or {})
    assert "retries" not in (model.model_kwargs or {})


def test_classic_template_uses_compact_one_page_geometry():
    tpl = get_template("classic")
    assert r"\documentclass[10pt,letterpaper]{article}" in tpl
    assert r"\usepackage[top=0.45in, bottom=0.45in, left=0.5in, right=0.5in]{geometry}" in tpl
    assert r"\usepackage{parskip}" not in tpl
    assert "topsep=1pt, itemsep=0pt, parsep=0pt" in tpl


def test_fallback_ats_audit_does_not_hardcode_100_for_low_overlap():
    from app.agents.fallback import fallback_ats_audit

    latex = r"""
    \documentclass{article}
    \begin{document}
    \section{Experience}
    Built desktop tools.
    \section{Education}
    BS Computer Science
    \section{Projects}
    CLI Calculator
    \section{Skills}
    Excel, Word
    \end{document}
    """
    res = fallback_ats_audit(
        latex_source=latex,
        job_description="Senior Distributed Systems Engineer using Rust Kubernetes Kafka Terraform gRPC",
    )
    assert res.score < 100
    assert any("Low keyword overlap" in w for w in res.warnings)


@pytest.mark.asyncio
async def test_verifier_enforces_strict_one_page_pdf_via_pymupdf(monkeypatch):
    import pymupdf

    from app.services.pdf_service import get_pdf_page_count

    doc_2 = pymupdf.open()
    doc_2.new_page()
    doc_2.new_page()
    two_page_pdf = doc_2.tobytes()
    doc_2.close()
    assert get_pdf_page_count(two_page_pdf) == 2

    doc_1 = pymupdf.open()
    doc_1.new_page()
    one_page_pdf = doc_1.tobytes()
    doc_1.close()
    assert get_pdf_page_count(one_page_pdf) == 1

    monkeypatch.setattr(verifier_agent, "has_effective_groq", lambda *_a, **_k: False)
    latex = r"""
\documentclass[10pt,letterpaper]{article}
\begin{document}
Jane Doe
\section{Experience}
Built Python FastAPI microservices.
\section{Skills}
Python, FastAPI
\end{document}
"""
    fake_mcp = AsyncMock(
        return_value={
            "passed": True,
            "score": 92,
            "ats_score": 92,
            "similarity_score": 88,
            "issues": [],
            "feedback": "Passed ATS Engine MCP.",
            "mode": "ats_engine_mcp",
        }
    )

    review_fail, ok_fail, _, _ = await verifier_agent.verify_resume_with_groq_agent(
        latex_source=latex,
        job_description="Python FastAPI Engineer",
        profile={"full_name": "Jane Doe"},
        compile_fn=AsyncMock(return_value=(True, two_page_pdf, "")),
        ats_eval_fn=fake_mcp,
    )
    assert ok_fail is True
    assert review_fail["passed"] is False
    assert review_fail["page_count"] == 2
    assert review_fail["evals"]["latex_and_pdf_eval"]["one_page_ok"] is False
    assert (
        "Resume compiled to 2 pages; tighten bullets and spacing to fit strictly on 1 page"
        in review_fail["feedback"]
    )

    review_ok, ok_pass, _, _ = await verifier_agent.verify_resume_with_groq_agent(
        latex_source=latex,
        job_description="Python FastAPI Engineer",
        profile={"full_name": "Jane Doe"},
        compile_fn=AsyncMock(return_value=(True, one_page_pdf, "")),
        ats_eval_fn=fake_mcp,
    )
    assert ok_pass is True
    assert review_ok["passed"] is True
    assert review_ok["page_count"] == 1
    assert review_ok["evals"]["latex_and_pdf_eval"]["one_page_ok"] is True


def test_trace_sanitizers_strip_raw_pdf_bytes_and_client_cls():
    from app.services.ats_mcp_service import _sanitize_ats_trace_inputs
    from app.services.supermemory_service import _strip_client_cls_from_trace

    ats_in = _sanitize_ats_trace_inputs(
        {"pdf_bytes": b"%PDF-1.7 sample", "latex_source": "...", "job_description": "JD"}
    )
    assert "pdf_bytes" not in ats_in
    assert ats_in["has_pdf_bytes"] is True
    assert ats_in["pdf_size_bytes"] == len(b"%PDF-1.7 sample")

    ver_out = verifier_agent._sanitize_verifier_outputs(
        ({"page_count": 1, "passed": True}, True, b"%PDF-1.7 sample", "")
    )
    assert ver_out["pdf_size_bytes"] == len(b"%PDF-1.7 sample")
    assert ver_out["page_count"] == 1
    assert "%PDF-1.7" not in str(ver_out)

    sm_in = _strip_client_cls_from_trace({"user_id": "u1", "jd_query": "Python", "client_cls": None})
    assert "client_cls" not in sm_in


def test_sse_web_search_step_accurately_reflects_skipped_state():
    steps_skipped = jd_resume_pipeline._emit_node_step(
        "web_search",
        {"company_info": "Verified", "web_search_status": "skipped", "web_search_reason": "verified_hitl"},
        {"company_url": "https://stripe.com"},
        company="Stripe",
        gemini_active=True,
    )
    assert steps_skipped[0]["status"] == "skipped"
    assert "Searching the web" not in steps_skipped[0]["message"]
    assert "skipped" in steps_skipped[0]["message"].lower()

    steps_ok = jd_resume_pipeline._emit_node_step(
        "web_search",
        {"company_info": "Company Summary: Stripe uses Go.", "web_search_status": "completed", "web_search_reason": "tavily"},
        {"company_url": "https://stripe.com"},
        company="Stripe",
        gemini_active=True,
    )
    assert steps_ok[0]["status"] == "completed"
    assert "Tavily" in steps_ok[0]["message"]
