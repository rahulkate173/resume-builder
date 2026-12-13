"""
backend/tests/test_orchestrators.py
Comprehensive tests for the Ingestion & Memory Orchestrator and
Resume Generation & LLMOps Orchestrator (matching final.pdf architecture).
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from app.agents import ingestion_orchestrator, jd_resume_pipeline, resume_orchestrator, verifier_agent
from app.core.database import get_db
from app.core.security import decode_token


class _FakeGitHubResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload
        self.headers = {}

    def json(self):
        return self._payload


class _FakeGitHubClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, url, params=None):
        _ = params
        if url.endswith("/user/repos") or "/users/" in url:
            return _FakeGitHubResponse(
                200,
                [
                    {
                        "name": "distributed-kv",
                        "full_name": "dev/distributed-kv",
                        "html_url": "https://github.com/dev/distributed-kv",
                        "description": "Raft consensus key-value engine with 99.9% uptime.",
                        "language": "python",
                        "topics": ["fastapi", "postgresql", "docker"],
                        "stargazers_count": 42,
                        "forks_count": 3,
                        "pushed_at": "2026-10-01T10:00:00Z",
                        "private": False,
                        "fork": False,
                        "archived": False,
                        "size": 1200,
                    },
                    {
                        "name": "old-archived-noise",
                        "full_name": "dev/old-archived-noise",
                        "html_url": "https://github.com/dev/old-archived-noise",
                        "archived": True,
                        "fork": False,
                        "size": 500,
                    },
                ],
            )
        return _FakeGitHubResponse(404, {})


@pytest.mark.asyncio
async def test_ingestion_orchestrator_end_to_end_dedup_idempotency_and_token_safety(db_setup, monkeypatch):
    uid = f"ing-{uuid.uuid4().hex[:8]}"
    db = get_db()
    await db.profiles.update_one(
        {"user_id": uid},
        {"$set": {"user_id": uid, "github_username": "dev", "skills": ["Python"]}},
        upsert=True,
    )

    secret_gh_token = "gho_super_secret_oauth_token_123456789"
    monkeypatch.setattr(
        ingestion_orchestrator,
        "get_github_oauth_status",
        AsyncMock(return_value={"connected": True, "login": "dev"}),
    )

    class _VaultCtx:
        async def __aenter__(self):
            return type("C", (), {"access_token": secret_gh_token, "source": "user_oauth"})()

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr(ingestion_orchestrator, "use_user_github_context", lambda *_a, **_k: _VaultCtx())
    monkeypatch.setattr(
        ingestion_orchestrator.github_sync_service,
        "_fetch_repo_artifacts",
        AsyncMock(
            return_value=(
                {"Python": 8000},
                "pyproject.toml",
                "fastapi>=0.115",
                True,
                "[![CI](https://img.shields.io/badge.svg)](x)\n## Installation\npip install foo\n## Architecture\nBuilt Distributed KV serving 50ms p99 latency with Bearer " + secret_gh_token,
                True,
            )
        ),
    )
    monkeypatch.setattr(
        ingestion_orchestrator.github_sync_service,
        "distill_repo_brief_with_groq",
        AsyncMock(
            return_value=(
                "Engineered Distributed KV using FastAPI and PostgreSQL achieving 50ms p99 latency and 99.9% availability.",
                True,
            )
        ),
    )

    sm_upserts: list[dict] = []

    async def fake_upsert(u, repo_meta, summary_text, client_cls=None):
        sm_upserts.append({"user_id": u, "repo": repo_meta, "summary": summary_text})
        return True

    monkeypatch.setattr(ingestion_orchestrator, "upsert_repo_memory", fake_upsert)
    monkeypatch.setattr(ingestion_orchestrator, "has_effective_supermemory", lambda: True)

    # Overlapping LinkedIn project + partial failure notice on secondary check shouldn't block GitHub ingestion
    linkedin_import = {
        "projects": [
            {
                "name": "distributed-kv",
                "link": "https://github.com/dev/distributed-kv",
                "tech_stack": ["postgresql", "FastAPI", "Redis"],
                "duration": "2026-01 to Present",
                "bullets": ["Reduced tail latency to 50ms across 3 regions."],
            }
        ]
    }

    res1 = await ingestion_orchestrator.run_ingestion_orchestrator(
        uid,
        linkedin_import=linkedin_import,
        client_cls=_FakeGitHubClient,
    )

    assert len(res1["canonical_records"]) == 1  # GitHub + LinkedIn merged via dedup!
    rec = res1["canonical_records"][0]
    assert set(rec["sources"]) == {"github", "linkedin"}
    assert "FastAPI" in rec["tech_stack"]
    assert "PostgreSQL" in rec["tech_stack"]
    assert "Redis" in rec["tech_stack"]
    assert "50ms" in rec["verified_metrics"]
    assert secret_gh_token not in str(res1)
    assert secret_gh_token not in str(sm_upserts)
    assert res1["telemetry"]["deduplicated_merged"] == 1
    assert res1["telemetry"]["supermemory_upserted"] == 1

    # Raw payload & Canonical DB persistence checks
    raw_doc = await db.raw_repo_artifacts.find_one({"user_id": uid, "source_id": "github:dev/distributed-kv"})
    assert raw_doc is not None
    assert secret_gh_token not in str(raw_doc)
    assert await db.canonical_projects.count_documents({"user_id": uid}) == 1

    # Re-run idempotency: still 1 canonical project record (not duplicated)
    res2 = await ingestion_orchestrator.run_ingestion_orchestrator(
        uid,
        linkedin_import=linkedin_import,
        client_cls=_FakeGitHubClient,
    )
    assert await db.canonical_projects.count_documents({"user_id": uid}) == 1
    assert res2["telemetry"]["canonical_count"] == 1


@pytest.mark.asyncio
async def test_ingestion_orchestrator_tolerates_linkedin_partial_failure(db_setup, monkeypatch):
    uid = f"ing-pf-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(
        ingestion_orchestrator,
        "get_github_oauth_status",
        AsyncMock(return_value={"connected": False}),
    )
    res = await ingestion_orchestrator.run_ingestion_orchestrator(
        uid,
        linkedin_import={"error": "OAuth token expired"},
        profile={"user_id": uid},
    )
    assert res["connection_status"]["partial_failures"]
    assert any("linkedin_import" in f for f in res["connection_status"]["partial_failures"])
    assert res["canonical_records"] == []


@pytest.mark.asyncio
async def test_resume_orchestrator_needs_profile_sync_branch(db_setup):
    uid = f"sync-check-{uuid.uuid4().hex[:8]}"
    out = await resume_orchestrator.run_resume_orchestrator(
        user_id=uid,
        role="Backend Engineer",
        jd="Need Python FastAPI Kubernetes engineers with distributed systems experience.",
        profile={"user_id": uid},
        require_profile_sync_check=True,
    )
    assert out["status"] == "NEEDS_PROFILE_SYNC"
    assert out["needs_profile_sync"] is True
    assert out["state"]["profile_validation"]["needs_profile_sync"] is True
    assert "canonical_projects" in out["state"]["profile_validation"]["missing_fields"]


@pytest.mark.asyncio
async def test_resume_orchestrator_full_flow_factuality_layout_loop_and_hitl(db_setup, monkeypatch):
    uid = f"orch-{uuid.uuid4().hex[:8]}"
    db = get_db()
    await db.canonical_projects.insert_one(
        {
            "canonical_id": "github:dev__distributed-kv",
            "user_id": uid,
            "name": "distributed-kv",
            "full_name": "dev/distributed-kv",
            "tech_stack": ["Python", "FastAPI", "PostgreSQL", "Docker"],
            "impact_summary": "Engineered Raft key-value engine achieving 50ms p99 latency.",
            "problem_solved": "High-availability metadata storage.",
            "evidence_bullets": ["Achieved 50ms p99 latency in Raft cluster."],
            "verified_metrics": ["50ms"],
            "stars": 42,
        }
    )
    await db.profiles.update_one(
        {"user_id": uid},
        {
            "$set": {
                "user_id": uid,
                "full_name": "Alex Rivera",
                "email": "alex@example.com",
                "skills": ["Python", "FastAPI", "PostgreSQL", "Docker"],
                "experience": [
                    {
                        "company": "CoreData",
                        "role": "Software Engineer",
                        "duration": "2023-2026",
                        "bullets": ["Built FastAPI gateway services handling 2k RPS."],
                    }
                ],
                "last_ingestion_at": "2026-12-10T00:00:00+00:00",
            }
        },
        upsert=True,
    )

    # Mock external network/subprocess dependencies deterministically
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_web_search_agent",
        AsyncMock(return_value="Company builds cloud databases focused on reliability."),
    )
    monkeypatch.setattr(resume_orchestrator, "has_effective_supermemory", lambda: True)
    monkeypatch.setattr(
        resume_orchestrator,
        "search_relevant_repos",
        AsyncMock(
            return_value=[
                {
                    "name": "distributed-kv",
                    "full_name": "dev/distributed-kv",
                    "language": "Python",
                    "topics": ["FastAPI", "PostgreSQL", "Docker"],
                    "summary": "Engineered Raft key-value engine achieving 50ms p99 latency.",
                    "bullets": ["Achieved 50ms p99 latency in Raft cluster."],
                    "verified_metrics": ["50ms"],
                    "stars": 42,
                    "score": 0.92,
                }
            ]
        ),
    )

    gen_calls = 0

    async def fake_generate(**kwargs):
        nonlocal gen_calls
        gen_calls += 1
        # Iteration 1 intentionally hallucinates "999% speedup" -> caught by independent_factual_verifier!
        # Also iteration 1 compiles to 2 pages -> caught by one_page_and_layout_validator!
        metric_claim = "Achieved 999% speedup and built distributed-kv with 50ms p99." if gen_calls == 1 else "Built distributed-kv achieving 50ms p99 latency using FastAPI and PostgreSQL."
        return rf"""\documentclass[10pt,letterpaper]{{article}}
\begin{{document}}
\section{{Summary}}
Backend Engineer skilled in Python, FastAPI, PostgreSQL.
\section{{Experience}}
Software Engineer at CoreData (2023-2026). Built FastAPI gateway services handling 2k RPS.
\section{{Projects}}
distributed-kv: {metric_claim}
\end{{document}}"""

    monkeypatch.setattr(jd_resume_pipeline, "_resume_generate_agent", fake_generate)

    compile_calls = 0

    async def fake_compile(_latex):
        nonlocal compile_calls
        compile_calls += 1
        return True, b"%PDF-1.7 compiled-sample", ""

    monkeypatch.setattr(resume_orchestrator, "compile_latex_to_pdf", fake_compile)
    monkeypatch.setattr(
        resume_orchestrator,
        "get_pdf_page_count",
        lambda _b: 2 if compile_calls == 1 else 1,
    )
    monkeypatch.setattr(
        resume_orchestrator,
        "extract_pdf_text_and_links",
        lambda _b: ("distributed-kv CoreData FastAPI PostgreSQL", []),
    )
    monkeypatch.setattr(verifier_agent, "has_effective_groq", lambda *_a, **_k: False)
    monkeypatch.setattr(
        resume_orchestrator,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(
            return_value={
                "passed": True,
                "score": 88,
                "ats_score": 88,
                "similarity_score": 84,
                "experience_relevance_score": 85,
                "latex_valid": True,
                "issues": [],
                "feedback": "Strong match.",
                "mode": "ats_engine_mcp",
            }
        ),
    )

    # Track calls to input_and_profile_validation to verify HITL resume NEVER restarts validation!
    validation_calls = 0
    orig_validate = resume_orchestrator._input_and_profile_validation_node

    async def tracked_validate(state):
        nonlocal validation_calls
        validation_calls += 1
        return await orig_validate(state)

    monkeypatch.setattr(resume_orchestrator, "_input_and_profile_validation_node", tracked_validate)
    # Rebuild test graph with monkeypatched node
    monkeypatch.setattr(
        resume_orchestrator,
        "_resume_orchestrator_graph",
        resume_orchestrator.build_resume_orchestrator_graph(),
    )

    tid = f"tid-{uuid.uuid4().hex[:8]}"
    first = await resume_orchestrator.run_resume_orchestrator(
        user_id=uid,
        role="Senior Backend Engineer",
        url="https://coredata.io",
        company="CoreData",
        jd="Must have Python, FastAPI, PostgreSQL, Docker. Nice to have Kubernetes.",
        template="classic",
        enable_hitl=True,
        max_revisions=3,
        thread_id=tid,
    )

    assert validation_calls == 1
    assert gen_calls == 2  # Iteration 1 failed factuality + 2 pages, iteration 2 passed cleanly!
    assert first["status"] == "AWAITING_APPROVAL"
    assert first["interrupt"]["page_count"] == 1
    assert first["interrupt"]["grounding_score"] == 1.0
    assert first["interrupt"]["telemetry"]["ats_score"] == 88
    assert "%PDF-1.7" not in str(first)  # Zero raw PDF bytes/base64 leaked in orchestrator output!

    # HITL Edit Loop -> routes back to project_relevance_ranker WITHOUT re-running Profile Validation!
    edited = await resume_orchestrator.resume_orchestrator_hitl(
        thread_id=tid,
        decision={
            "approved": False,
            "target": "ranker",
            "human_feedback": "Emphasize PostgreSQL query optimization.",
        },
    )
    assert validation_calls == 1  # Still 1! Did NOT restart from Profile Validation!
    assert gen_calls == 3
    assert edited["status"] == "AWAITING_APPROVAL"

    # Approve final resume
    approved = await resume_orchestrator.resume_orchestrator_hitl(
        thread_id=tid,
        decision={"approved": True},
    )
    assert validation_calls == 1
    assert approved["status"] == "APPROVED"
    assert approved["state"]["telemetry"]["pass_evals"] is True


@pytest.mark.asyncio
async def test_orchestrator_endpoints_and_user_isolation(client, monkeypatch):
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"oa_{uuid.uuid4().hex[:6]}",
            "email": f"oa-{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
        },
    )
    assert reg_a.status_code in (200, 201)
    token_a = reg_a.json()["access_token"]
    uid_a = decode_token(token_a)["sub"]

    reg_b = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"ob_{uuid.uuid4().hex[:6]}",
            "email": f"ob-{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
        },
    )
    assert reg_b.status_code in (200, 201)
    token_b = reg_b.json()["access_token"]

    monkeypatch.setattr(
        "app.routers.profiles.run_ingestion_orchestrator",
        AsyncMock(return_value={"connection_status": {}, "canonical_records": [], "telemetry": {}}),
    )
    ing_resp = await client.post(
        "/api/v1/profiles/ingest",
        json={"include_private": False},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert ing_resp.status_code == 200

    monkeypatch.setattr(
        "app.routers.jd_resume.get_orchestrator_thread_state",
        AsyncMock(return_value={"user_id": uid_a, "thread_id": "t-owned"}),
    )
    forbidden = await client.post(
        "/api/v1/jd-resume/orchestrate/hitl/resume",
        json={"thread_id": "t-owned", "approved": True},
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert forbidden.status_code == 403
