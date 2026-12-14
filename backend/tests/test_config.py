"""Tests for deployment-sensitive backend settings."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_production_settings_require_a_strong_jwt_secret():
    settings = Settings(debug=False, jwt_secret_key="s" * 48)

    assert settings.jwt_secret_key == "s" * 48


def test_github_token_supports_personal_access_token_environment_name(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "test-token")

    settings = Settings(_env_file=None, jwt_secret_key="s" * 48)

    assert settings.has_github is True
    assert settings.github_access_token == "test-token"


@pytest.mark.parametrize(
    ("origins", "expected"),
    [
        ("https://app.example.com", ["https://app.example.com"]),
        (
            "https://app.example.com, https://admin.example.com",
            ["https://app.example.com", "https://admin.example.com"],
        ),
        (
            ' ["https://app.example.com/", "https://admin.example.com"] ',
            ["https://app.example.com", "https://admin.example.com"],
        ),
        (
            "https://app.example.com/",
            ["https://app.example.com"],
        ),
    ],
)
def test_allowed_origins_support_environment_value_formats(
    monkeypatch, origins, expected
):
    monkeypatch.setenv("ALLOWED_ORIGINS", origins)

    settings = Settings(_env_file=None, jwt_secret_key="s" * 48)

    assert settings.allowed_origins == expected


def test_allowed_origins_normalize_trailing_slashes_in_lists():
    settings = Settings(
        _env_file=None,
        allowed_origins=["https://app.example.com/", " https://admin.example.com/ "],
        jwt_secret_key="s" * 48,
    )

    assert settings.allowed_origins == [
        "https://app.example.com",
        "https://admin.example.com",
    ]


@pytest.mark.parametrize(
    "secret",
    ["short", "change-me-in-production-supersecret-key"],
)
def test_production_settings_reject_weak_jwt_secrets(secret):
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(debug=False, jwt_secret_key=secret)


def test_groq_base_url_strips_openai_v1_suffix_and_defaults_model():
    settings = Settings(
        _env_file=None,
        jwt_secret_key="s" * 48,
        groq_base_url="https://api.groq.com/openai/v1/",
        groq_agent_model="",
    )
    assert settings.groq_base_url == "https://api.groq.com"
    assert settings.groq_agent_model == "qwen/qwen3.8-27b"


def test_default_allowed_origins_include_local_and_production():
    settings = Settings(_env_file=None, jwt_secret_key="s" * 48)
    assert "http://localhost:5173" in settings.allowed_origins
    assert "http://127.0.0.1:5173" in settings.allowed_origins
    assert "https://resume-builder-rho-sooty.vercel.app" in settings.allowed_origins
    assert "https://buildcv-team.vercel.app" in settings.allowed_origins
