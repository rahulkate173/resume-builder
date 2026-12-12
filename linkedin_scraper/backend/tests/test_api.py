"""API endpoint tests using FastAPI TestClient and mocked Apify execution."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

SAMPLE_JSON_PATH = (
    Path(__file__).resolve().parents[2] / "EXAMPLE_dataset_linkedin-profile-scraper.json"
)


def _make_client(apify_token: str = "test_token_123") -> TestClient:
    settings = Settings(
        apify_token=apify_token,
        sample_data_path=SAMPLE_JSON_PATH,
        cache_ttl_seconds=60,
    )
    app = create_app(settings)
    return TestClient(app)


def test_health_endpoint_does_not_expose_token() -> None:
    with _make_client("secret_apify_token_value") as client:
        resp = client.get("/api/v1/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["apify_configured"] is True
    assert body["single_profile_only"] is True
    assert body["sample_available"] is True
    assert "secret_apify_token_value" not in resp.text


def test_sample_profile_endpoint() -> None:
    with _make_client() as client:
        resp = client.get("/api/v1/profiles/sample")

    assert resp.status_code == 200
    body = resp.json()
    assert body["is_sample"] is True
    assert body["profile"]["full_name"] == "Yashodeep Hundiwale"
    assert len(body["profile"]["certifications"]) == 5


def test_scrape_rejects_bulk_urls() -> None:
    with _make_client() as client:
        resp = client.post(
            "/api/v1/profiles/scrape",
            json={
                "linkedin_url": "https://www.linkedin.com/in/a,https://www.linkedin.com/in/b"
            },
        )

    assert resp.status_code == 422
    assert resp.json()["error_code"] == "INVALID_PROFILE_URL"


def test_scrape_single_profile_success_and_cache(monkeypatch) -> None:
    sample_item = json.loads(SAMPLE_JSON_PATH.read_text(encoding="utf-8"))[0]
    call_count = 0

    with _make_client() as client:
        service = client.app.state.apify_service

        def fake_apify_sync(normalized_url: str, scraper_mode: str):
            nonlocal call_count
            call_count += 1
            assert normalized_url == "https://www.linkedin.com/in/yashodeep-hundiwale-609029280"
            return "run_abc_123", sample_item

        monkeypatch.setattr(service, "_run_apify_actor_sync", fake_apify_sync)

        first = client.post(
            "/api/v1/profiles/scrape",
            json={"linkedin_url": "https://www.linkedin.com/in/yashodeep-hundiwale-609029280/"},
        )
        assert first.status_code == 200
        assert first.json()["cached"] is False
        assert first.json()["run_id"] == "run_abc_123"
        assert call_count == 1

        second = client.post(
            "/api/v1/profiles/scrape",
            json={"linkedin_url": "https://www.linkedin.com/in/yashodeep-hundiwale-609029280"},
        )
        assert second.status_code == 200
        assert second.json()["cached"] is True
        assert call_count == 1

        refreshed = client.post(
            "/api/v1/profiles/scrape",
            json={
                "linkedin_url": "https://www.linkedin.com/in/yashodeep-hundiwale-609029280",
                "force_refresh": True,
            },
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["cached"] is False
        assert call_count == 2


def test_scrape_missing_token_returns_503() -> None:
    with _make_client(apify_token="") as client:
        resp = client.post(
            "/api/v1/profiles/scrape",
            json={"linkedin_url": "https://www.linkedin.com/in/williamhgates"},
        )

    assert resp.status_code == 503
    assert resp.json()["error_code"] == "CONFIGURATION_ERROR"
