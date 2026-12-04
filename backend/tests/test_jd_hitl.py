"""backend/tests/test_jd_hitl.py — Tests for Human-in-the-Loop company verification and GitHub project selection."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from app.agents import jd_resume_pipeline
from app.services.latex_templates import get_template


async def _register_user(client) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"hitl_{suffix}",
            "email": f"hitl_{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_prepare_and_company_search_endpoints_return_hitl_candidates(
    client, monkeypatch
):
    headers = await _register_user(client)
    await client.put(
        "/api/v1/profiles/me",
        headers=headers,
        json={
            "full_name": "Rahul Kate",
            "github_username": "rahulkate173",
            "projects": [
                {"name": "Existing Proj 1", "tech_stack": "Python", "bullets": ["Did X"]},
                {"name": "Existing Proj 2", "tech_stack": "PyTorch", "bullets": ["Did Y"]},
            ],
        },
    )

    monkeypatch.setattr(
        jd_resume_pipeline,
        "_web_search_agent",
        AsyncMock(return_value="Company Summary: Acme AI builds enterprise ML tooling."),
    )
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_summary_agent",
        AsyncMock(return_value="Skills: Python, PyTorch\nFocus: ML systems\nProduct: Acme AI"),
    )
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_github_repo_agent",
        AsyncMock(
            return_value=(
                [
                    {"name": "repo-a", "description": "ML pipeline", "language": "Python", "topics": [], "stars": 10, "url": "https://github.com/rahulkate173/repo-a", "relevance_score": 2},
                    {"name": "repo-b", "description": "FastAPI tool", "language": "Python", "topics": [], "stars": 5, "url": "https://github.com/rahulkate173/repo-b", "relevance_score": 1},
                    {"name": "repo-c", "description": "CLI helper", "language": "Go", "topics": [], "stars": 1, "url": "https://github.com/rahulkate173/repo-c", "relevance_score": 0},
                ],
                "completed",
                "",
            )
        ),
    )

    prep_resp = await client.post(
        "/api/v1/jd-resume/prepare",
        headers=headers,
        json={
            "job_role": "ML Engineer",
            "company": "Acme AI",
            "job_description": "Build PyTorch and Python ML inference pipelines at Acme AI.",
        },
    )
    assert prep_resp.status_code == 200
    body = prep_resp.json()
    assert body["company"] == "Acme AI"
    assert "Acme AI builds" in body["company_info"]
    assert len(body["profile_projects"]) == 2
    assert len(body["github_repos"]) == 3
    assert body["default_max_projects"] == 2

    monkeypatch.setattr(
        "app.routers.jd_resume._web_search_agent",
        AsyncMock(return_value="Company Summary: Acme Robotics builds autonomous drones."),
    )
    research_resp = await client.post(
        "/api/v1/jd-resume/company-search",
        headers=headers,
        json={
            "job_role": "ML Engineer",
            "company": "Acme Robotics",
            "job_description": "Build PyTorch and Python ML inference pipelines.",
        },
    )
    assert research_resp.status_code == 200
    assert "Acme Robotics" in research_resp.json()["company_info"]


@pytest.mark.asyncio
async def test_run_jd_pipeline_honors_hitl_verified_company_and_selected_projects(monkeypatch):
    web_search_mock = AsyncMock(side_effect=AssertionError("web_search should be skipped when verified_company_info is supplied"))
    github_mock = AsyncMock(side_effect=AssertionError("github fetch should be skipped when selected_github_repos is supplied"))

    captured: dict = {}

    async def fake_generate(**kwargs):
        captured["summary"] = kwargs["summary"]
        captured["profile"] = kwargs["profile"]
        captured["github_repos"] = kwargs["github_repos"]
        captured["max_projects"] = kwargs["max_projects"]
        updated = jd_resume_pipeline._profile_with_github_projects(
            kwargs["profile"], kwargs["github_repos"], max_projects=kwargs["max_projects"]
        )
        captured["final_projects"] = updated["projects"]
        return jd_resume_pipeline._deterministic_fill(
            get_template("executive"), updated, kwargs["job_role"], kwargs["company"]
        )

    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", web_search_mock)
    monkeypatch.setattr(jd_resume_pipeline, "_github_repo_agent", github_mock)
    monkeypatch.setattr(jd_resume_pipeline, "_summary_agent", AsyncMock(return_value="Skills: Python, PyTorch\nFocus: ML\nProduct: Verified"))
    monkeypatch.setattr(jd_resume_pipeline, "_resume_generate_agent", fake_generate)
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 90, "ats_score": 90, "similarity_score": 88, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "r-hitl"}))

    result = await jd_resume_pipeline.run_jd_pipeline(
        job_role="ML Engineer",
        company="Concpt",
        job_description="Build Python and PyTorch SLM reasoning systems.",
        profile={
            "full_name": "Rahul Kate",
            "github_username": "rahulkate173",
            "projects": [
                {"name": "Old Proj 1", "tech_stack": "C", "bullets": ["Old 1"]},
                {"name": "Old Proj 2", "tech_stack": "Java", "bullets": ["Old 2"]},
            ],
        },
        user_id="user-hitl",
        template_key="executive",
        verified_company_info="Concpt is an AI research lab building efficient SLM reasoning.",
        selected_profile_projects=[{"name": "Old Proj 2", "tech_stack": "Java", "bullets": ["Old 2"]}],
        selected_github_repos=[
            {"name": "slm-confidence", "description": "Confidence-gated SLM reasoning", "language": "Python", "topics": ["pytorch"], "url": "https://github.com/rahulkate173/slm-confidence"},
            {"name": "extra-repo", "description": "Second GitHub repo", "language": "Python", "topics": [], "url": "https://github.com/rahulkate173/extra-repo"},
        ],
        max_projects=3,
    )

    assert result.success is True
    assert captured["max_projects"] == 3
    assert [p["name"] for p in captured["final_projects"]] == [
        "Old Proj 2",
        "slm-confidence",
        "extra-repo",
    ]
    assert "slm-confidence" in result.final_latex
    assert "Old Proj 1" not in result.final_latex
