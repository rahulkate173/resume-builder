"""backend/tests/test_github_oauth.py — Security, boundary, and workflow tests for GitHub OAuth."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.agents import jd_resume_pipeline
from app.core.database import get_db
from app.core.secret_crypto import decrypt_secret
from app.services import github_oauth_service
from app.services.latex_templates import get_template


async def _register_user(client, prefix: str = "ghu") -> tuple[dict[str, str], dict]:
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


def _configure_oauth(monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "test-gh-client-id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-gh-client-secret")
    from app.core.config import get_settings

    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_github_oauth_config_and_minimum_scopes(client, monkeypatch):
    _configure_oauth(monkeypatch)
    cfg = await client.get("/api/v1/auth/github/config")
    assert cfg.status_code == 200
    body = cfg.json()
    assert body["enabled"] is True
    assert body["login_scopes"] == ["read:user", "user:email"]
    assert body["repo_scopes"] == ["repo"]

    # Open redirect attempt rejected
    bad_redirect = await client.post(
        "/api/v1/auth/github/start",
        json={"redirect_uri": "https://evil.example/auth/github/callback"},
    )
    assert bad_redirect.status_code == 400
    assert bad_redirect.json()["detail"]["code"] == "invalid_redirect_uri"

    # Connect flow requires auth
    unauth = await client.post("/api/v1/github/oauth/start", json={})
    assert unauth.status_code == 403


@pytest.mark.asyncio
async def test_github_login_oauth_flow_state_replay_and_expiry(client, monkeypatch):
    _configure_oauth(monkeypatch)

    start_resp = await client.post(
        "/api/v1/auth/github/start",
        json={"redirect_uri": "http://localhost:5173/auth/github/callback"},
    )
    assert start_resp.status_code == 200
    state = start_resp.json()["state"]
    assert "scope=read%3Auser+user%3Aemail" in start_resp.json()["authorize_url"]

    class MockLoginClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, data=None, **_kwargs):
            assert url == github_oauth_service.GITHUB_ACCESS_TOKEN_URL
            assert data["code"] == "login-code-123"
            return _FakeResponse(200, {"access_token": "gho_login_only_token_9999", "scope": "read:user,user:email"})

        async def get(self, url, **_kwargs):
            if url.endswith("/user"):
                return _FakeResponse(
                    200,
                    {
                        "id": 990011,
                        "login": "octo-dev",
                        "name": "Octo Dev",
                        "avatar_url": "https://avatars.githubusercontent.com/u/990011",
                        "html_url": "https://github.com/octo-dev",
                    },
                )
            if url.endswith("/user/emails"):
                return _FakeResponse(
                    200,
                    [{"email": "octo.dev@example.com", "primary": True, "verified": True}],
                )
            raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(github_oauth_service.httpx, "AsyncClient", MockLoginClient)

    cb_resp = await client.post(
        "/api/v1/auth/github/callback",
        json={"code": "login-code-123", "state": state},
    )
    assert cb_resp.status_code == 200
    login_data = cb_resp.json()
    assert "access_token" in login_data
    assert login_data["github_login"] == "octo-dev"
    assert login_data["is_new_user"] is True
    assert "gho_login_only_token_9999" not in cb_resp.text

    # Confirm user profile was created and NO repo OAuth token was persisted for login-only flow
    me_headers = {"Authorization": f"Bearer {login_data['access_token']}"}
    me = (await client.get("/api/v1/auth/me", headers=me_headers)).json()
    assert me["auth_provider"] == "github"
    assert me["github_login"] == "octo-dev"
    secret_doc = await get_db().user_secrets.find_one({"user_id": me["id"]})
    assert secret_doc is None

    # Password login on GitHub-only user fails cleanly with 401 (no crash)
    pw_resp = await client.post(
        "/api/v1/auth/login",
        json={"username": me["username"], "password": "AnyPassword123!"},
    )
    assert pw_resp.status_code == 401

    # Replaying the same OAuth state is rejected
    replay_resp = await client.post(
        "/api/v1/auth/github/callback",
        json={"code": "login-code-123", "state": state},
    )
    assert replay_resp.status_code == 400
    assert replay_resp.json()["detail"]["code"] == "state_replayed"

    # Expired state is rejected
    expired_start = await client.post(
        "/api/v1/auth/github/start",
        json={"redirect_uri": "http://localhost:5173/auth/github/callback"},
    )
    expired_state = expired_start.json()["state"]
    import hashlib

    state_hash = hashlib.sha256(expired_state.encode()).hexdigest()
    await get_db().github_oauth_states.update_one(
        {"state_hash": state_hash},
        {"$set": {"expires_at": datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)}},
    )
    exp_resp = await client.post(
        "/api/v1/auth/github/callback",
        json={"code": "x", "state": expired_state},
    )
    assert exp_resp.status_code == 400
    assert exp_resp.json()["detail"]["code"] == "state_expired"


@pytest.mark.asyncio
async def test_connect_repos_oauth_boundaries_and_cross_user_isolation(client, monkeypatch):
    _configure_oauth(monkeypatch)
    headers_a, user_a = await _register_user(client, "alice")
    headers_b, _user_b = await _register_user(client, "bob")

    # User A initiates connect OAuth
    start_a = await client.post(
        "/api/v1/github/oauth/start",
        headers=headers_a,
        json={"redirect_uri": "http://localhost:5173/auth/github/callback"},
    )
    assert start_a.status_code == 200
    state_a = start_a.json()["state"]

    # User B tries to redeem User A's state -> 403 forbidden
    hijack = await client.post(
        "/api/v1/github/oauth/callback",
        headers=headers_b,
        json={"code": "steal-code", "state": state_a},
    )
    assert hijack.status_code == 403
    assert hijack.json()["detail"]["code"] == "oauth_user_mismatch"

    # User A starts fresh and connects cleanly
    start_a2 = await client.post(
        "/api/v1/github/oauth/start",
        headers=headers_a,
        json={"redirect_uri": "http://localhost:5173/auth/github/callback"},
    )
    state_a2 = start_a2.json()["state"]
    raw_gh_token = "gho_AliceSecretOAuthToken9876"

    class MockConnectClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, **_kwargs):
            assert url == github_oauth_service.GITHUB_ACCESS_TOKEN_URL
            return _FakeResponse(200, {"access_token": raw_gh_token, "scope": "repo"})

        async def get(self, url, **_kwargs):
            if url.endswith("/user"):
                return _FakeResponse(
                    200,
                    {
                        "id": 771122,
                        "login": "alice-gh",
                        "avatar_url": "https://avatars.githubusercontent.com/u/771122",
                        "html_url": "https://github.com/alice-gh",
                    },
                )
            if url.endswith("/user/repos"):
                return _FakeResponse(
                    200,
                    [
                        {
                            "id": 1,
                            "name": "private-llm-agent",
                            "full_name": "alice-gh/private-llm-agent",
                            "description": "Private enterprise RAG orchestrator",
                            "html_url": "https://github.com/alice-gh/private-llm-agent",
                            "language": "Python",
                            "topics": ["langgraph", "fastapi"],
                            "stargazers_count": 3,
                            "fork": False,
                            "private": True,
                        },
                        {
                            "id": 2,
                            "name": "unselected-private-notes",
                            "full_name": "alice-gh/unselected-private-notes",
                            "description": "Personal scratchpad",
                            "html_url": "https://github.com/alice-gh/unselected-private-notes",
                            "language": "Markdown",
                            "topics": [],
                            "stargazers_count": 0,
                            "fork": False,
                            "private": True,
                        },
                    ],
                    headers={"X-OAuth-Scopes": "repo"},
                )
            if url.endswith("/repos/alice-gh/private-llm-agent"):
                return _FakeResponse(
                    200,
                    {
                        "name": "private-llm-agent",
                        "full_name": "alice-gh/private-llm-agent",
                        "description": "Private enterprise RAG orchestrator",
                        "html_url": "https://github.com/alice-gh/private-llm-agent",
                        "language": "Python",
                        "topics": ["langgraph", "fastapi"],
                        "stargazers_count": 3,
                        "private": True,
                    },
                )
            if url.endswith("/repos/alice-gh/private-llm-agent/languages"):
                return _FakeResponse(200, {"Python": 12000, "TypeScript": 3000})
            if url.endswith("/repos/alice-gh/private-llm-agent/readme"):
                readme_raw = (
                    "# Private LLM Agent\n"
                    "Built multi-agent RAG with ghp_SecretLeak1234567890abcdef and FastAPI."
                )
                return _FakeResponse(
                    200,
                    {"content": base64.b64encode(readme_raw.encode()).decode()},
                )
            raise AssertionError(f"Unexpected URL: {url}")

        async def request(self, method, url, **_kwargs):
            assert method == "DELETE"
            assert "/applications/test-gh-client-id/token" in url
            return _FakeResponse(204)

    monkeypatch.setattr(github_oauth_service.httpx, "AsyncClient", MockConnectClient)

    cb_a = await client.post(
        "/api/v1/github/oauth/callback",
        headers=headers_a,
        json={"code": "alice-code", "state": state_a2},
    )
    assert cb_a.status_code == 200
    status_a = cb_a.json()
    assert status_a["connected"] is True
    assert status_a["github_login"] == "alice-gh"
    assert status_a["masked_token"] == "gho_••••9876"
    assert status_a["selected_repos"] == []
    assert raw_gh_token not in cb_a.text

    # Confirm encrypted token in MongoDB
    stored = await get_db().user_secrets.find_one({"user_id": user_a["id"]})
    assert stored["github_oauth_encrypted_token"].startswith("v1:")
    assert raw_gh_token not in stored["github_oauth_encrypted_token"]
    assert decrypt_secret(stored["github_oauth_encrypted_token"]) == raw_gh_token

    # User B cannot see Alice's GitHub connection or list Alice's repos
    status_b = await client.get("/api/v1/github/oauth/status", headers=headers_b)
    assert status_b.status_code == 200
    assert status_b.json()["connected"] is False
    assert status_b.json()["github_login"] == ""
    repos_b = await client.get("/api/v1/github/oauth/repos", headers=headers_b)
    assert repos_b.status_code == 401

    # Alice lists authorized repos (none selected by default!)
    repos_a = await client.get("/api/v1/github/oauth/repos", headers=headers_a)
    assert repos_a.status_code == 200
    repo_list = repos_a.json()["repositories"]
    assert len(repo_list) == 2
    assert all(r["selected"] is False for r in repo_list)

    # Alice explicitly selects ONLY private-llm-agent
    sel_resp = await client.put(
        "/api/v1/github/oauth/selected-repos",
        headers=headers_a,
        json={
            "repositories": [
                {
                    "full_name": "alice-gh/private-llm-agent",
                    "name": "private-llm-agent",
                    "private": True,
                    "url": "https://github.com/alice-gh/private-llm-agent",
                }
            ]
        },
    )
    assert sel_resp.status_code == 200
    assert len(sel_resp.json()["selected_repos"]) == 1

    # Ephemeral context preview redacts embedded secrets and does not retain README in DB
    ctx_resp = await client.post(
        "/api/v1/github/oauth/repos/context",
        headers=headers_a,
        json={"full_name": "alice-gh/private-llm-agent"},
    )
    assert ctx_resp.status_code == 200
    ctx_body = ctx_resp.json()
    assert ctx_body["retained_in_db"] is False
    assert "ghp_SecretLeak" not in ctx_body["context_summary"]
    assert "[REDACTED]" in ctx_body["context_summary"]
    assert "Built multi-agent RAG" in ctx_body["context_summary"]

    stored_after = await get_db().user_secrets.find_one({"user_id": user_a["id"]})
    assert "Built multi-agent RAG" not in str(stored_after)

    # JD HITL prepare includes Alice's explicitly selected private repo (and NOT unselected-private-notes!)
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_web_search_agent",
        AsyncMock(return_value="Company Summary: Acme AI"),
    )
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_summary_agent",
        AsyncMock(return_value="Skills: Python, LangGraph, FastAPI\nFocus: Agents\nProduct: Acme"),
    )
    monkeypatch.setattr(
        jd_resume_pipeline,
        "_github_repo_agent",
        AsyncMock(return_value=([], "completed", "")),
    )

    prep_a = await client.post(
        "/api/v1/jd-resume/prepare",
        headers=headers_a,
        json={
            "job_role": "AI Engineer",
            "company": "Acme AI",
            "job_description": "Build LangGraph and FastAPI multi-agent systems.",
        },
    )
    assert prep_a.status_code == 200
    prep_body = prep_a.json()
    assert prep_body["github_oauth_connected"] is True
    assert [r["full_name"] for r in prep_body["github_repos"]] == ["alice-gh/private-llm-agent"]
    assert prep_body["github_repos"][0]["private"] is True

    # Run JD pipeline with selected private repo -> injects sanitized context, retains no raw private content in resumes.github_repos_used
    monkeypatch.setattr(jd_resume_pipeline, "compile_latex_to_pdf", AsyncMock(return_value=(True, b"%PDF", "")))
    monkeypatch.setattr(
        jd_resume_pipeline,
        "evaluate_resume_with_ats_mcp",
        AsyncMock(return_value={"passed": True, "score": 92, "ats_score": 92, "similarity_score": 88, "feedback": "ok", "mode": "ats_engine_mcp"}),
    )

    result = await jd_resume_pipeline.run_jd_pipeline(
        job_role="AI Engineer",
        company="Acme AI",
        job_description="Build LangGraph and FastAPI multi-agent systems.",
        profile={"full_name": "Alice Dev", "github_username": "alice-gh", "projects": []},
        user_id=user_a["id"],
        template_key="executive",
        verified_company_info="Acme AI",
        selected_profile_projects=[],
        selected_github_repos=prep_body["github_repos"],
        max_projects=2,
    )
    assert result.success is True
    assert "private-llm-agent" in result.final_latex
    assert "Built multi-agent RAG" in result.final_latex
    assert "ghp_SecretLeak" not in result.final_latex
    assert raw_gh_token not in result.final_latex

    # User B cannot generate using Alice's private repo
    with pytest.raises(github_oauth_service.GitHubOAuthError) as exc_info:
        await jd_resume_pipeline.run_jd_pipeline(
            job_role="AI Engineer",
            company="Acme AI",
            job_description="Build LangGraph systems.",
            profile={"full_name": "Bob", "projects": []},
            user_id=_user_b["id"],
            verified_company_info="Acme AI",
            selected_profile_projects=[],
            selected_github_repos=[
                {
                    "name": "private-llm-agent",
                    "full_name": "alice-gh/private-llm-agent",
                    "private": True,
                    "url": "https://github.com/alice-gh/private-llm-agent",
                }
            ],
            max_projects=2,
        )
    assert exc_info.value.status_code == 401

    # Disconnect wipes encrypted token and selected repos
    disc = await client.delete("/api/v1/github/oauth/connection", headers=headers_a)
    assert disc.status_code == 200
    assert disc.json()["disconnected"] is True
    assert disc.json()["github_revoked_remotely"] is True
    assert "https://github.com/settings/applications" == disc.json()["revocation_url"]

    status_after_disc = await client.get("/api/v1/github/oauth/status", headers=headers_a)
    assert status_after_disc.json()["connected"] is False
    assert status_after_disc.json()["selected_repos"] == []


@pytest.mark.asyncio
async def test_failure_states_revoked_rate_limit_inaccessible_and_public_fallback(client, monkeypatch):
    _configure_oauth(monkeypatch)
    headers, user = await _register_user(client, "erruser")

    start = await client.post(
        "/api/v1/github/oauth/start",
        headers=headers,
        json={"redirect_uri": "http://localhost:5173/auth/github/callback"},
    )
    state = start.json()["state"]

    class MockFailureClient:
        mode = "connect"

        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return _FakeResponse(200, {"access_token": "gho_ErrUserToken12345", "scope": "repo"})

        async def get(self, url, **_kwargs):
            if url.endswith("/user"):
                return _FakeResponse(200, {"id": 554433, "login": "err-gh", "html_url": "https://github.com/err-gh"})
            if self.mode == "rate_limit":
                return _FakeResponse(
                    403,
                    {"message": "API rate limit exceeded"},
                    headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1790000000"},
                )
            if self.mode == "missing_scope":
                return _FakeResponse(403, {"message": "Insufficient scope"})
            if self.mode == "inaccessible_repo":
                return _FakeResponse(404, {"message": "Not Found"})
            if self.mode == "revoked":
                return _FakeResponse(401, {"message": "Bad credentials"})
            return _FakeResponse(200, [])

    monkeypatch.setattr(github_oauth_service.httpx, "AsyncClient", MockFailureClient)
    cb = await client.post(
        "/api/v1/github/oauth/callback",
        headers=headers,
        json={"code": "c1", "state": state},
    )
    assert cb.status_code == 200

    # 1) Rate limit -> 429, token stays connected
    MockFailureClient.mode = "rate_limit"
    rl = await client.get("/api/v1/github/oauth/repos", headers=headers)
    assert rl.status_code == 429
    assert rl.json()["detail"]["code"] == "github_rate_limited"
    assert (await client.get("/api/v1/github/oauth/status", headers=headers)).json()["connected"] is True

    # 2) Inaccessible specific repo -> 404 github_repo_inaccessible
    MockFailureClient.mode = "inaccessible_repo"
    inacc = await client.post(
        "/api/v1/github/oauth/repos/context",
        headers=headers,
        json={"full_name": "err-gh/deleted-private-repo"},
    )
    assert inacc.status_code == 404
    assert inacc.json()["detail"]["code"] == "github_repo_inaccessible"

    # 3) Missing permissions -> 403 github_missing_permissions
    MockFailureClient.mode = "missing_scope"
    perm = await client.get("/api/v1/github/oauth/repos", headers=headers)
    assert perm.status_code == 403
    assert perm.json()["detail"]["code"] == "github_missing_permissions"

    # 4) Revoked token -> 401 github_token_revoked, marks revoked & clears token
    MockFailureClient.mode = "revoked"
    rev = await client.get("/api/v1/github/oauth/repos", headers=headers)
    assert rev.status_code == 401
    assert rev.json()["detail"]["code"] == "github_token_revoked"
    st_rev = (await client.get("/api/v1/github/oauth/status", headers=headers)).json()
    assert st_rev["status"] == "revoked"
    assert st_rev["connected"] is False

    # 5) Public-repository fetch remains functional even after OAuth revocation!
    class MockPublicClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params=None):
            assert url == "https://api.github.com/users/octocat/repos"
            return _FakeResponse(
                200,
                [
                    {
                        "name": "public-tool",
                        "description": "Public repo still works",
                        "html_url": "https://github.com/octocat/public-tool",
                        "language": "Python",
                        "topics": [],
                        "stargazers_count": 5,
                        "fork": False,
                    }
                ],
            )

    monkeypatch.setattr("app.routers.profiles.httpx.AsyncClient", MockPublicClient)
    pub_resp = await client.post(
        "/api/v1/profiles/github/repos",
        headers=headers,
        json={"github_username": "octocat"},
    )
    assert pub_resp.status_code == 200
    assert pub_resp.json()["repositories"][0]["name"] == "public-tool"
