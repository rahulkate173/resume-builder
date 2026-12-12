"""backend/tests/test_google_oauth.py — Security, boundary, and workflow tests for Google OAuth."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from app.core.database import get_db
from app.services import google_oauth_service


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _configure_google_oauth(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-google-client-secret")
    from app.core.config import get_settings

    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_google_oauth_config_and_redirect_validation(client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    from app.core.config import get_settings

    get_settings.cache_clear()

    cfg_disabled = await client.get("/api/v1/auth/google/config")
    assert cfg_disabled.status_code == 200
    assert cfg_disabled.json()["enabled"] is False

    _configure_google_oauth(monkeypatch)
    cfg = await client.get("/api/v1/auth/google/config")
    assert cfg.status_code == 200
    body = cfg.json()
    assert body["enabled"] is True
    assert body["login_scopes"] == ["openid", "email", "profile"]

    bad_redirect = await client.post(
        "/api/v1/auth/google/start",
        json={"redirect_uri": "https://evil.example/auth/google/callback"},
    )
    assert bad_redirect.status_code == 400
    assert bad_redirect.json()["detail"]["code"] == "invalid_redirect_uri"


@pytest.mark.asyncio
async def test_google_login_oauth_flow_state_replay_and_expiry(client, monkeypatch):
    _configure_google_oauth(monkeypatch)

    start_resp = await client.post(
        "/api/v1/auth/google/start",
        json={"redirect_uri": "http://localhost:5173/auth/google/callback"},
    )
    assert start_resp.status_code == 200
    state = start_resp.json()["state"]
    assert "scope=openid+email+profile" in start_resp.json()["authorize_url"]

    class MockGoogleClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, data=None, **_kwargs):
            assert url == google_oauth_service.GOOGLE_TOKEN_URL
            assert data["code"] == "google-code-123"
            assert data["grant_type"] == "authorization_code"
            return _FakeResponse(200, {"access_token": "ya29.google_access_token"})

        async def get(self, url, **_kwargs):
            assert url == google_oauth_service.GOOGLE_USERINFO_URL
            return _FakeResponse(
                200,
                {
                    "sub": "109876543210",
                    "email": "ada.lovelace@gmail.com",
                    "email_verified": True,
                    "name": "Ada Lovelace",
                    "picture": "https://lh3.googleusercontent.com/a/example",
                },
            )

    monkeypatch.setattr(google_oauth_service.httpx, "AsyncClient", MockGoogleClient)

    cb_resp = await client.post(
        "/api/v1/auth/google/callback",
        json={"code": "google-code-123", "state": state},
    )
    assert cb_resp.status_code == 200
    login_data = cb_resp.json()
    assert "access_token" in login_data
    assert login_data["google_email"] == "ada.lovelace@gmail.com"
    assert login_data["is_new_user"] is True
    assert "ya29.google_access_token" not in cb_resp.text

    me_headers = {"Authorization": f"Bearer {login_data['access_token']}"}
    me = (await client.get("/api/v1/auth/me", headers=me_headers)).json()
    assert me["auth_provider"] == "google"
    assert me["google_email"] == "ada.lovelace@gmail.com"

    profile = await get_db().profiles.find_one({"user_id": me["id"]})
    assert profile is not None
    assert profile["full_name"] == "Ada Lovelace"
    assert profile["email"] == "ada.lovelace@gmail.com"

    # Password login on Google-only user fails cleanly with 401
    pw_resp = await client.post(
        "/api/v1/auth/login",
        json={"username": me["username"], "password": "AnyPassword123!"},
    )
    assert pw_resp.status_code == 401

    # Replaying the same state is rejected
    replay_resp = await client.post(
        "/api/v1/auth/google/callback",
        json={"code": "google-code-123", "state": state},
    )
    assert replay_resp.status_code == 400
    assert replay_resp.json()["detail"]["code"] == "state_replayed"

    # Expired state is rejected
    expired_start = await client.post("/api/v1/auth/google/start", json={})
    expired_state = expired_start.json()["state"]
    state_hash = google_oauth_service.hashlib.sha256(expired_state.encode("utf-8")).hexdigest()
    await get_db().google_oauth_states.update_one(
        {"state_hash": state_hash},
        {"$set": {"expires_at": google_oauth_service._utcnow() - timedelta(seconds=5)}},
    )
    expired_resp = await client.post(
        "/api/v1/auth/google/callback",
        json={"code": "google-code-123", "state": expired_state},
    )
    assert expired_resp.status_code == 400
    assert expired_resp.json()["detail"]["code"] == "state_expired"


@pytest.mark.asyncio
async def test_google_login_links_existing_verified_email_and_rejects_unverified(client, monkeypatch):
    _configure_google_oauth(monkeypatch)
    suffix = uuid.uuid4().hex[:8]
    email = f"existing_{suffix}@example.com"
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"local_{suffix}",
            "email": email,
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201

    start_resp = await client.post("/api/v1/auth/google/start", json={})
    state = start_resp.json()["state"]

    class MockVerifiedClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, **_kwargs):
            return _FakeResponse(200, {"access_token": "ya29.existing"})

        async def get(self, url, **_kwargs):
            return _FakeResponse(
                200,
                {
                    "sub": f"google-sub-{suffix}",
                    "email": email,
                    "email_verified": True,
                    "name": "Existing User",
                },
            )

    monkeypatch.setattr(google_oauth_service.httpx, "AsyncClient", MockVerifiedClient)
    cb_resp = await client.post(
        "/api/v1/auth/google/callback",
        json={"code": "code-ok", "state": state},
    )
    assert cb_resp.status_code == 200
    assert cb_resp.json()["is_new_user"] is False

    # Unverified Google email must be rejected
    start_unverified = await client.post("/api/v1/auth/google/start", json={})
    unverified_state = start_unverified.json()["state"]

    class MockUnverifiedClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, **_kwargs):
            return _FakeResponse(200, {"access_token": "ya29.unverified"})

        async def get(self, url, **_kwargs):
            return _FakeResponse(
                200,
                {
                    "sub": "unverified-sub-1",
                    "email": "spoofed@example.com",
                    "email_verified": False,
                    "name": "Unverified",
                },
            )

    monkeypatch.setattr(google_oauth_service.httpx, "AsyncClient", MockUnverifiedClient)
    bad_cb = await client.post(
        "/api/v1/auth/google/callback",
        json={"code": "code-bad", "state": unverified_state},
    )
    assert bad_cb.status_code == 400
    assert bad_cb.json()["detail"]["code"] == "email_not_verified"
