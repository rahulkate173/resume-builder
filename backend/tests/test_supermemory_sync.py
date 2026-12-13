"""backend/tests/test_supermemory_sync.py — Tests for Supermemory caching, all-repo sync, noise gate, and Top-8 -> Top-4 re-ranking."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import jd_resume_pipeline
from app.core.config import get_settings
from app.core.database import get_db
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.services import github_oauth_service, github_sync_service, secrets_service, supermemory_service
from app.services.latex_templates import get_template


async def _register_user(client, prefix: str = "smu") -> tuple[dict[str, str], dict]:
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


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_supermemory_and_github_oauth_secret_contexts(client, monkeypatch):
    headers, user = await _register_user(client, "secctx")
    uid = user["id"]

    # Configure server fallback
    monkeypatch.setenv("SUPERMEMORY_API_KEY", "sm_server_fallback_key_1234")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_server_fallback_token_1234")
    get_settings.cache_clear()

    # Initially falls back to server env
    async with secrets_service.use_user_supermemory_context(uid) as sm_ctx:
        assert sm_ctx.source == "server_env"
        assert secrets_service.get_effective_supermemory_api_key() == "sm_server_fallback_key_1234"
        assert secrets_service.has_effective_supermemory() is True

    # Save BYOK Supermemory key via Secrets API
    put_resp = await client.put(
        "/api/v1/secrets/supermemory",
        headers=headers,
        json={"api_key": "sm_user_byok_secret_9876", "label": "My Supermemory"},
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["has_key"] is True
    assert put_resp.json()["masked_key"] == "sm_u••••9876"
    assert "sm_user_byok_secret_9876" not in put_resp.text

    stored = await get_db().user_secrets.find_one({"user_id": uid})
    assert stored["supermemory_encrypted_key"].startswith("v1:")
    assert decrypt_secret(stored["supermemory_encrypted_key"]) == "sm_user_byok_secret_9876"

    # BYOK key overrides server fallback inside async ContextVar
    async with secrets_service.use_user_supermemory_context(uid) as sm_ctx:
        assert sm_ctx.source == "user_secret"
        assert secrets_service.get_effective_supermemory_api_key() == "sm_user_byok_secret_9876"

    # Save encrypted GitHub OAuth token in user_secrets and resolve via use_user_github_context
    await get_db().user_secrets.update_one(
        {"user_id": uid},
        {
            "$set": {
                "github_oauth_encrypted_token": encrypt_secret("gho_user_oauth_token_5555"),
                "github_oauth_masked_token": "gho_••••5555",
                "github_oauth_login": "octo-byok",
                "github_oauth_scopes": ["repo"],
                "github_oauth_status": "active",
            }
        },
    )
    async with secrets_service.use_user_github_context(uid) as gh_ctx:
        assert gh_ctx.source == "user_oauth"
        assert gh_ctx.access_token == "gho_user_oauth_token_5555"
        assert gh_ctx.github_login == "octo-byok"
        assert secrets_service.get_effective_github_token() == "gho_user_oauth_token_5555"

    gh_sec = await client.get("/api/v1/secrets/github-oauth", headers=headers)
    assert gh_sec.status_code == 200
    assert gh_sec.json()["connected"] is True
    assert gh_sec.json()["masked_token"] == "gho_••••5555"

    # Delete Supermemory BYOK key
    del_resp = await client.delete("/api/v1/secrets/supermemory", headers=headers)
    assert del_resp.status_code == 204
    st_after = await client.get("/api/v1/secrets/supermemory", headers=headers)
    assert st_after.json()["has_key"] is False


@pytest.mark.asyncio
async def test_supermemory_upsert_search_and_delete(monkeypatch):
    monkeypatch.setenv("SUPERMEMORY_API_KEY", "sm_test_api_key_123456")
    monkeypatch.setenv("SUPERMEMORY_BASE_URL", "https://api.supermemory.ai/")
    get_settings.cache_clear()

    recorded_calls: list[tuple[str, str, dict]] = []

    class MockSupermemoryClient:
        def __init__(self, **kwargs):
            self.headers = kwargs.get("headers") or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, json=None):
            recorded_calls.append(("POST", url, json))
            if url.endswith("/v3/documents"):
                return _FakeResponse(200, {"id": "doc-1", "status": "queued"})
            if url.endswith("/v3/search"):
                return _FakeResponse(
                    200,
                    {
                        "results": [
                            {
                                "customId": "u-1:alice__rag-agent",
                                "similarity": 0.91,
                                "memory": "Project: rag-agent | Stars: 42 | Last Updated: 2026-12-01T00:00:00Z | Stack: Python, LangGraph\nSummary: Multi-agent RAG pipeline built with LangGraph.",
                                "metadata": {
                                    "repo_name": "rag-agent",
                                    "full_name": "alice/rag-agent",
                                    "url": "https://github.com/alice/rag-agent",
                                    "stars": 42,
                                    "pushed_at": "2026-12-01T00:00:00Z",
                                    "has_readme": True,
                                    "primary_language": "Python",
                                    "private": True,
                                    "skills": ["Python", "LangGraph"],
                                },
                            }
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        async def request(self, method, url, json=None):
            recorded_calls.append((method, url, json))
            return _FakeResponse(200, {"deleted": 1})

    monkeypatch.setattr(supermemory_service.httpx, "AsyncClient", MockSupermemoryClient)

    ok = await supermemory_service.upsert_repo_memory(
        "u-1",
        {
            "name": "rag-agent",
            "full_name": "alice/rag-agent",
            "url": "https://github.com/alice/rag-agent",
            "stars": 42,
            "pushed_at": "2026-12-01T00:00:00Z",
            "has_readme": True,
            "primary_language": "Python",
            "languages": ["Python"],
            "skills": ["LangGraph"],
            "private": True,
        },
        "Multi-agent RAG pipeline built with LangGraph.",
    )
    assert ok is True
    method, url, payload = recorded_calls[0]
    assert method == "POST"
    assert url == "https://api.supermemory.ai/v3/documents"
    assert payload["customId"] == "u-1:alice__rag-agent"
    assert payload["containerTags"] == ["user:u-1", "github_repo"]
    assert payload["metadata"]["has_readme"] is True
    assert payload["metadata"]["stars"] == 42
    assert payload["content"].startswith("Project: rag-agent | Stars: 42 | Last Updated: 2026-12-01T00:00:00Z")

    hits = await supermemory_service.search_relevant_repos("u-1", "Python LangGraph engineer", limit=8)
    assert len(hits) == 1
    assert hits[0]["name"] == "rag-agent"
    assert hits[0]["supermemory_score"] == pytest.approx(0.91)
    assert hits[0]["private"] is True
    assert "Multi-agent RAG pipeline" in hits[0]["summary"] if "summary" in hits[0] else "Multi-agent RAG pipeline" in hits[0]["context_summary"]

    deleted = await supermemory_service.delete_user_repo_memories("u-1")
    assert deleted is True
    assert recorded_calls[-1] == (
        "DELETE",
        "https://api.supermemory.ai/v3/documents/bulk",
        {"containerTags": ["user:u-1"]},
    )


@pytest.mark.asyncio
async def test_github_sync_noise_gate_delta_skip_and_disconnect_cleanup(client, monkeypatch):
    monkeypatch.setenv("SUPERMEMORY_API_KEY", "sm_sync_key_123456")
    get_settings.cache_clear()

    headers, user = await _register_user(client, "syncuser")
    uid = user["id"]

    await get_db().user_secrets.insert_one(
        {
            "user_id": uid,
            "github_oauth_encrypted_token": encrypt_secret("gho_sync_token_9999"),
            "github_oauth_masked_token": "gho_••••9999",
            "github_oauth_login": "sync-dev",
            "github_oauth_scopes": ["repo"],
            "github_oauth_status": "active",
        }
    )

    artifact_calls: list[str] = []
    upserted_ids: list[str] = []
    bulk_deleted: list[dict] = []

    class MockCombinedAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params=None):
            if url.endswith("/user/repos"):
                assert params["type"] == "owner"
                return _FakeResponse(
                    200,
                    [
                        # 1. Valid private repo with lowercase readme.md & pyproject.toml
                        {
                            "name": "valid-private-ml",
                            "full_name": "sync-dev/valid-private-ml",
                            "description": "Private ML inference engine",
                            "html_url": "https://github.com/sync-dev/valid-private-ml",
                            "language": "Python",
                            "topics": ["pytorch", "fastapi"],
                            "stargazers_count": 15,
                            "pushed_at": "2026-12-05T10:00:00Z",
                            "fork": False,
                            "archived": False,
                            "size": 120,
                            "private": True,
                        },
                        # 2. Forked repo -> noise gate skip
                        {
                            "name": "forked-lib",
                            "full_name": "sync-dev/forked-lib",
                            "fork": True,
                            "archived": False,
                            "size": 50,
                            "pushed_at": "2026-12-04T10:00:00Z",
                        },
                        # 3. Archived repo -> noise gate skip
                        {
                            "name": "old-archived",
                            "full_name": "sync-dev/old-archived",
                            "fork": False,
                            "archived": True,
                            "size": 50,
                            "pushed_at": "2025-01-01T10:00:00Z",
                        },
                        # 4. Empty repo (size == 0) -> noise gate skip
                        {
                            "name": "empty-repo",
                            "full_name": "sync-dev/empty-repo",
                            "fork": False,
                            "archived": False,
                            "size": 0,
                            "pushed_at": "2026-12-01T10:00:00Z",
                        },
                        # 5. Repo with neither README nor dependency manifest -> skip
                        {
                            "name": "no-artifacts",
                            "full_name": "sync-dev/no-artifacts",
                            "fork": False,
                            "archived": False,
                            "size": 12,
                            "pushed_at": "2026-12-02T10:00:00Z",
                        },
                    ],
                )

            artifact_calls.append(url)
            if url == "https://api.github.com/repos/sync-dev/valid-private-ml/languages":
                return _FakeResponse(200, {"Python": 9000, "Docker": 500})
            if url == "https://api.github.com/repos/sync-dev/valid-private-ml/contents/pyproject.toml":
                pyproject = '[project]\ndependencies = ["fastapi>=0.115", "torch>=2.0"]\n'
                return _FakeResponse(200, {"content": base64.b64encode(pyproject.encode()).decode()})
            if url == "https://api.github.com/repos/sync-dev/valid-private-ml/contents/README.md":
                return _FakeResponse(404, {"message": "Not Found"})
            if url == "https://api.github.com/repos/sync-dev/valid-private-ml/contents/readme.md":
                readme = "High-throughput inference server built with FastAPI and PyTorch. Supports quantized batching."
                return _FakeResponse(200, {"content": base64.b64encode(readme.encode()).decode()})

            if url == "https://api.github.com/repos/sync-dev/no-artifacts/languages":
                return _FakeResponse(200, {"Shell": 200})
            if "/contents/" in url:
                return _FakeResponse(404, {"message": "Not Found"})

            raise AssertionError(f"Unexpected URL: {url}")

        async def post(self, url, json=None):
            if url.endswith("/v3/documents"):
                upserted_ids.append(json["customId"])
                return _FakeResponse(200, {"id": "doc-ok"})
            return _FakeResponse(404, {})

        async def request(self, method, url, json=None):
            if method == "DELETE" and url.endswith("/v3/documents/bulk"):
                bulk_deleted.append(json)
                return _FakeResponse(200, {"deleted": 1})
            return _FakeResponse(204, {})

    monkeypatch.setattr(github_sync_service.httpx, "AsyncClient", MockCombinedAsyncClient)

    # First sync: 1 synced, 3 noise skipped, 1 no-artifacts skipped
    sync1 = await client.post("/api/v1/profiles/github/sync", headers=headers, json={})
    assert sync1.status_code == 200
    body1 = sync1.json()
    assert body1["total_discovered"] == 5
    assert body1["synced"] == 1
    assert body1["supermemory_upserted"] == 1
    assert body1["skipped_noise"] == 3
    assert body1["skipped_no_artifacts"] == 1
    assert body1["skipped_unchanged"] == 0
    assert upserted_ids == [f"{uid}:sync-dev__valid-private-ml"]

    profile_doc = await get_db().profiles.find_one({"user_id": uid})
    assert profile_doc["github_sync_state"]["sync-dev/valid-private-ml"]["pushed_at"] == "2026-12-05T10:00:00Z"
    assert profile_doc["github_sync_state"]["sync-dev/valid-private-ml"]["supermemory_synced"] is True
    assert len(profile_doc["github_synced_repos"]) == 1

    # Second sync with same pushed_at -> delta check skips valid-private-ml!
    artifact_calls.clear()
    upserted_ids.clear()
    sync2 = await client.post("/api/v1/profiles/github/sync", headers=headers)
    assert sync2.status_code == 200
    body2 = sync2.json()
    assert body2["synced"] == 0
    assert body2["skipped_unchanged"] == 1
    assert upserted_ids == []
    assert not any("valid-private-ml" in call for call in artifact_calls)

    # If supermemory_synced was False in DB, re-sync backfills Supermemory without re-fetching GitHub artifacts
    await get_db().profiles.update_one(
        {"user_id": uid},
        {"$set": {"github_sync_state.sync-dev/valid-private-ml.supermemory_synced": False}},
    )
    sync3 = await client.post("/api/v1/profiles/github/sync", headers=headers)
    assert sync3.status_code == 200
    assert sync3.json()["supermemory_upserted"] == 1
    assert upserted_ids == [f"{uid}:sync-dev__valid-private-ml"]
    assert not any("valid-private-ml" in call for call in artifact_calls)

    # Disconnect via DELETE /api/v1/auth/github -> wipes profile cache + deletes Supermemory docs
    disc = await client.delete("/api/v1/auth/github", headers=headers)
    assert disc.status_code == 200
    assert disc.json()["disconnected"] is True
    assert bulk_deleted == [{"containerTags": [f"user:{uid}"]}]

    profile_after = await get_db().profiles.find_one({"user_id": uid})
    assert profile_after["github_sync_state"] == {}
    assert profile_after["github_synced_repos"] == []


@pytest.mark.asyncio
async def test_top8_to_top4_reranker_and_jd_pipeline_supermemory_and_fallbacks(monkeypatch):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    jd_summary = "Skills: Python, FastAPI, LangGraph, Docker\nFocus: AI agents\nProduct: Acme"

    # Create 8 candidates; top 4 should favor semantic + JD skill overlap + recency + README/stars
    candidates = [
        {
            "name": f"proj-{i}",
            "full_name": f"u/proj-{i}",
            "url": f"https://github.com/u/proj-{i}",
            "supermemory_score": 0.90 - i * 0.08,
            "language": "Python" if i in (0, 1, 2, 4) else "Rust",
            "skills": ["Python", "FastAPI", "LangGraph"] if i in (0, 2, 4) else ["CLI"],
            "pushed_at": (now - timedelta(days=5 if i < 4 else 400)).isoformat(),
            "has_readme": i < 5,
            "stars": 30 if i == 0 else 2,
            "context_summary": "FastAPI LangGraph agent" if i in (0, 2, 4) else "Legacy utility",
        }
        for i in range(8)
    ]

    top4 = jd_resume_pipeline.rerank_repo_candidates(candidates, jd_summary, top_k=4, now=now)
    assert len(top4) == 4
    assert top4[0]["name"] == "proj-0"
    assert "proj-2" in [r["name"] for r in top4]
    assert all("composite_score" in r for r in top4)

    # Now test full JD pipeline SSE stream with Supermemory returning 8 candidates -> Stage 6 gets Top 4
    captured_gen_repos: list[list[dict]] = []

    async def fake_generate(**kwargs):
        captured_gen_repos.append(list(kwargs["github_repos"]))
        return jd_resume_pipeline._deterministic_fill(
            get_template("executive"),
            jd_resume_pipeline._profile_with_github_projects(
                kwargs["profile"], kwargs["github_repos"], max_projects=kwargs["max_projects"]
            ),
            kwargs["job_role"],
            kwargs["company"],
        )

    monkeypatch.setattr(jd_resume_pipeline, "_web_search_agent", AsyncMock(return_value="Acme AI"))
    monkeypatch.setattr(jd_resume_pipeline, "_summary_agent", AsyncMock(return_value=jd_summary))
    monkeypatch.setattr(jd_resume_pipeline, "_resume_generate_agent", fake_generate)
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 91, "ats_score": 91, "similarity_score": 88, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )
    monkeypatch.setattr(jd_resume_pipeline, "_persist_jd_resume", AsyncMock(return_value={"resume_id": "res-sm"}))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "search_relevant_repos",
        AsyncMock(return_value=candidates),
    )

    steps = []
    async for step in jd_resume_pipeline.run_jd_pipeline_stream(
        job_role="AI Engineer",
        company="Acme",
        job_description="Python FastAPI LangGraph AI agent platform.",
        profile={"full_name": "Alice Dev", "github_username": "alice", "projects": []},
        user_id="user-sm-1",
        template_key="executive",
        max_projects=4,
    ):
        steps.append(step)

    assert len(captured_gen_repos[0]) == 4
    assert any("Supermemory" in s.get("message", "") for s in steps if s.get("agent") == "github")
    assert steps[-1]["type"] == "done"

    # Fallback path: Supermemory returns 0 hits, MongoDB cache absent -> falls back to direct GitHub API search
    monkeypatch.setattr(jd_resume_pipeline, "search_relevant_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(jd_resume_pipeline, "_load_cached_synced_repos", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_github_repo_agent",
        AsyncMock(
            return_value=(
                [
                    {
                        "name": "fallback-gh-api",
                        "description": "Python FastAPI service",
                        "language": "Python",
                        "topics": ["fastapi"],
                        "stars": 9,
                        "url": "https://github.com/alice/fallback-gh-api",
                    }
                ],
                "completed",
                "",
            )
        ),
    )
    captured_gen_repos.clear()
    res = await jd_resume_pipeline.run_jd_pipeline(
        job_role="AI Engineer",
        company="Acme",
        job_description="Python FastAPI service.",
        profile={"full_name": "Alice Dev", "github_username": "alice", "projects": []},
        user_id="user-sm-2",
    )
    assert res.success is True
    assert [r["name"] for r in captured_gen_repos[0]] == ["fallback-gh-api"]
