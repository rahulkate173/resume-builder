"""backend/tests/test_linkedin_scraper_integration.py — Tests for LinkedIn scraper profile integration."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from app.core.database import get_db
from app.services import linkedin_scraper_service


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _reset_linkedin_state():
    from app.core.config import get_settings

    linkedin_scraper_service.clear_linkedin_scrape_cache()
    get_settings.cache_clear()
    yield
    linkedin_scraper_service.clear_linkedin_scrape_cache()
    get_settings.cache_clear()


def _load_sample_apify_item() -> dict:
    sample_path = (
        Path(__file__).resolve().parents[2]
        / "linkedin_scraper"
        / "EXAMPLE_dataset_linkedin-profile-scraper.json"
    )
    data = json.loads(sample_path.read_text(encoding="utf-8"))
    return data[0]


async def _register_fresh_user_headers(client) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"li_user_{suffix}",
            "email": f"li_user_{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_linkedin_status_and_url_validation(client, monkeypatch):
    headers = await _register_fresh_user_headers(client)
    monkeypatch.setenv("APIFY_TOKEN", "")
    from app.core.config import get_settings

    get_settings.cache_clear()
    status_resp = await client.get("/api/v1/profiles/linkedin/status", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["connected"] is False

    # Reject non-profile / bulk LinkedIn URLs using linkedin_scraper's validator
    monkeypatch.setenv("APIFY_TOKEN", "apify_api_test_token")
    get_settings.cache_clear()

    bad_resp = await client.post(
        "/api/v1/profiles/linkedin/scrape",
        headers=headers,
        json={"linkedin_url": "https://www.linkedin.com/company/openai/"},
    )
    assert bad_resp.status_code == 400
    assert bad_resp.json()["detail"]["code"] == "invalid_linkedin_url"


@pytest.mark.asyncio
async def test_linkedin_scrape_imports_resume_fields_merges_and_caches(
    client, monkeypatch
):
    headers = await _register_fresh_user_headers(client)
    monkeypatch.setenv("APIFY_TOKEN", "apify_api_test_token_123")
    from app.core.config import get_settings

    get_settings.cache_clear()

    # Pre-seed an existing GitHub project and phone so we verify merge preserves them
    await client.put(
        "/api/v1/profiles/me",
        headers=headers,
        json={
            "phone": "+91-9999999999",
            "projects": [
                {
                    "name": "Existing GitHub Repo",
                    "tech_stack": "FastAPI, React",
                    "duration": "2025",
                    "bullets": ["Already in profile"],
                    "link": "https://github.com/user/existing-repo",
                }
            ],
        },
    )

    sample_item = _load_sample_apify_item()
    apify_calls = {"runs": 0}

    class MockApifyHttpClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, params=None, json=None, **_kwargs):
            apify_calls["runs"] += 1
            assert "/acts/LpVuK3Zozwuipa5bp/runs" in url
            assert json["queries"] == ["https://www.linkedin.com/in/yashodeep-hundiwale-609029280"]
            return _FakeResponse(
                200,
                {"data": {"id": "run-1", "status": "SUCCEEDED", "defaultDatasetId": "ds-1"}},
            )

        async def get(self, url, **_kwargs):
            assert "/datasets/ds-1/items" in url
            return _FakeResponse(200, [sample_item])

    monkeypatch.setattr(linkedin_scraper_service.httpx, "AsyncClient", MockApifyHttpClient)

    resp = await client.post(
        "/api/v1/profiles/linkedin/scrape",
        headers=headers,
        json={"linkedin_url": "linkedin.com/in/yashodeep-hundiwale-609029280/"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is False
    assert body["applied"] is True
    assert body["linkedin_username"] == "yashodeep-hundiwale-609029280"
    assert body["counts"]["experience"] == 1
    assert body["counts"]["education"] == 2
    assert body["counts"]["projects"] == 1
    assert body["counts"]["certifications"] == 5
    assert body["counts"]["achievements"] == 1
    assert body["counts"]["featured_posts"] == 4
    assert body["counts"]["skills"] > 10

    # Non-resume LinkedIn noise must NOT be imported into profile
    imported = body["imported"]
    assert "more_profiles" not in imported
    assert "connections_count" not in imported
    assert "interests" not in imported
    assert "profile_picture_url" not in imported

    saved = body["profile"]
    assert saved["full_name"] == "Yashodeep Hundiwale"
    assert saved["phone"] == "+91-9999999999"
    # Existing GitHub project + scraped LinkedIn project both retained
    project_names = [p["name"] for p in saved["projects"]]
    assert "Existing GitHub Repo" in project_names
    assert "CAT vs DOG Classification" in project_names
    assert saved["achievements"][0]["title"] == "Oracle Certified Data Science Professional 2025"
    assert saved["featured_posts"][0]["title"] == "WebWale - Web Design and Development Agency"

    # Second call uses cache (no extra Apify run)
    cached_resp = await client.post(
        "/api/v1/profiles/linkedin/scrape",
        headers=headers,
        json={"linkedin_url": "https://www.linkedin.com/in/yashodeep-hundiwale-609029280"},
    )
    assert cached_resp.status_code == 200
    assert cached_resp.json()["cached"] is True
    assert apify_calls["runs"] == 1

    # Status shows connected, disconnect clears sync status while keeping resume sections
    st = await client.get("/api/v1/profiles/linkedin/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["connected"] is True

    dc = await client.delete("/api/v1/profiles/linkedin/connection", headers=headers)
    assert dc.status_code == 200
    assert dc.json()["disconnected"] is True

    me_profile = (await client.get("/api/v1/profiles/me", headers=headers)).json()
    assert len(me_profile["experience"]) == 1
    assert me_profile["linkedin_synced_at"] is None
