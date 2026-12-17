"""
backend/app/core/config.py
Application settings via pydantic-settings (reads from .env automatically).
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Optional

from pydantic import field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic_settings.sources import (
    DotEnvSettingsSource,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
)


class _RawAllowedOriginsSource:
    def prepare_field_value(
        self, field_name: str, field: FieldInfo, value: Any, value_is_complex: bool
    ) -> Any:
        if field_name == "allowed_origins" and isinstance(value, str):
            return value
        return super().prepare_field_value(
            field_name, field, value, value_is_complex
        )


class _AllowedOriginsEnvSource(_RawAllowedOriginsSource, EnvSettingsSource):
    pass


class _AllowedOriginsDotEnvSource(_RawAllowedOriginsSource, DotEnvSettingsSource):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ──────────────────────────────────────────────────────────────
    app_name: str = "AI Resume Builder"
    app_version: str = "2.1.0"
    debug: bool = False
    allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:80",
        "https://resume-builder-rho-sooty.vercel.app",
        "https://buildcv-team.vercel.app",
    ]

    # ── MongoDB ──────────────────────────────────────────────────────────
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "resume_builder"
    mongodb_max_pool_size: int = 20
    mongodb_min_pool_size: int = 5

    # ── JWT ──────────────────────────────────────────────────────────────
    jwt_secret_key: str = "change-me-in-production-supersecret-key"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24  # 24 hours
    jwt_refresh_expire_days: int = 7

    # ── Gemini (LangChain model for all agents) ────────────────────────────
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-3.5-flash"
    gemini_fallback_models: list[str] = [
        "gemini-3.5-flash-lite",
        "gemini-3.0-flash",
        "gemini-3.6-flash",
    ]
    gemini_max_retries: int = 4
    gemini_retry_base_delay_seconds: float = 1.5
    gemini_retry_max_delay_seconds: float = 24.0

    @property
    def gemini_model_options(self) -> list[str]:
        options = [self.gemini_model, *self.gemini_fallback_models]
        seen: list[str] = []
        for m in options:
            if m and m not in seen:
                seen.append(m)
        return seen

    # ── Tavily (Web Search Agent) ─────────────────────────────────────────
    tavily_api_key: Optional[str] = None

    # ── GitHub (Repo Fetch Agent & OAuth) ────────────────────────────────
    github_token: Optional[str] = None
    github_personal_access_token: Optional[str] = None
    github_client_id: Optional[str] = None
    github_client_secret: Optional[str] = None
    github_oauth_redirect_uri: Optional[str] = None
    github_oauth_login_scope: str = "read:user user:email"
    github_oauth_repo_scope: str = "repo"
    github_oauth_state_ttl_seconds: int = 600

    # ── Apify / LinkedIn Scraper ──────────────────────────────────────────
    apify_token: Optional[str] = None
    apify_api_token: Optional[str] = None
    apify_linkedin_actor_id: str = "LpVuK3Zozwuipa5bp"
    apify_linkedin_mode: str = "Profile details no email ($4 per 1k)"
    apify_linkedin_timeout_secs: int = 180
    linkedin_scraper_cache_ttl_seconds: int = 1800

    # ── Google (OAuth 2.0 Sign-In / Sign-Up) ──────────────────────────────
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    google_oauth_redirect_uri: Optional[str] = None
    google_oauth_login_scope: str = "openid email profile"
    google_oauth_state_ttl_seconds: int = 600

    # ── Supermemory (GitHub Repo Semantic Caching) ────────────────────────
    supermemory_api_key: Optional[str] = None
    supermemory_base_url: str = "https://api.supermemory.ai"

    # ── LangSmith (Agent Observability & Tracing) ─────────────────────────
    langsmith_tracing: bool = False
    langsmith_api_key: Optional[str] = None
    langsmith_project: str = "resume-builder"
    langsmith_endpoint: Optional[str] = None

    @field_validator("supermemory_base_url", mode="after")
    @classmethod
    def _normalize_supermemory_base_url(cls, value: str) -> str:
        cleaned = (value or "").strip().rstrip("/")
        return cleaned or "https://api.supermemory.ai"

    # ── Groq (small PDF parsing agent & Copilot) ──────────────────────────
    # Get a key at: https://console.groq.com
    groq_api_key: Optional[str] = None
    groq_agent_model: str = "qwen/qwen3.8-27b"
    copilot_groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_models: list[str] = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
    ]
    copilot_groq_fallback_models: list[str] = [
        "qwen/qwen3.8-27b",
        "llama-3.1-70b-versatile",
        "llama-3.1-8b-instant",
    ]
    groq_base_url: str = "https://api.groq.com"
    groq_timeout_seconds: float = 30.0
    groq_max_retries: int = 4
    groq_retry_base_delay_seconds: float = 1.5
    groq_retry_max_delay_seconds: float = 24.0

    @property
    def groq_model_options(self) -> list[str]:
        default_options = [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "meta-llama/llama-prompt-guard-2-86m",
            "llama-3.1-8b-instant",
            "llama-3.1-70b-versatile",
            "mixtral-8x7b-32768",
            "gemma2-9b-it",
        ]
        options = [self.groq_agent_model, *default_options]
        seen: list[str] = []
        for m in options:
            if m and m not in seen:
                seen.append(m)
        return seen

    @property
    def has_groq(self) -> bool:
        return bool(self.groq_api_key)

    @field_validator("groq_agent_model", mode="after")
    @classmethod
    def _default_groq_agent_model(cls, value: str) -> str:
        """An empty GROQ_AGENT_MODEL (e.g. from a local .env) falls back to the default."""
        return (value or "").strip() or "qwen/qwen3.8-27b"

    @field_validator("groq_base_url", mode="after")
    @classmethod
    def _normalize_groq_base_url(cls, value: str) -> str:
        """Groq SDK appends /openai/v1 itself; strip it if supplied via .env."""
        cleaned = (value or "").strip().rstrip("/")
        if cleaned.lower().endswith("/openai/v1"):
            cleaned = cleaned[: -len("/openai/v1")]
        return cleaned or "https://api.groq.com"

    # ── PDF / LaTeX backend ───────────────────────────────────────────────
    latex_backend: str = "latexonline"
    latex_online_url: str = "https://latexonline.cc/compile"

    # ── Rate limiting ─────────────────────────────────────────────────────
    rate_limit_per_minute: int = 60
    ai_rate_limit_per_minute: int = 10

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: EnvSettingsSource,
        dotenv_settings: DotEnvSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            _AllowedOriginsEnvSource(
                settings_cls,
                case_sensitive=env_settings.case_sensitive,
                env_prefix=env_settings.env_prefix,
                env_nested_delimiter=env_settings.env_nested_delimiter,
                env_ignore_empty=env_settings.env_ignore_empty,
                env_parse_none_str=env_settings.env_parse_none_str,
                env_parse_enums=env_settings.env_parse_enums,
            ),
            _AllowedOriginsDotEnvSource(
                settings_cls,
                env_file=dotenv_settings.env_file,
                env_file_encoding=dotenv_settings.env_file_encoding,
                case_sensitive=dotenv_settings.case_sensitive,
                env_prefix=dotenv_settings.env_prefix,
                env_nested_delimiter=dotenv_settings.env_nested_delimiter,
                env_ignore_empty=dotenv_settings.env_ignore_empty,
                env_parse_none_str=dotenv_settings.env_parse_none_str,
                env_parse_enums=dotenv_settings.env_parse_enums,
            ),
            file_secret_settings,
        )

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def parse_allowed_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return []

            if value.startswith("["):
                try:
                    origins = json.loads(value)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        "ALLOWED_ORIGINS must be a JSON array or comma-separated origins."
                    ) from exc
                if not isinstance(origins, list):
                    raise ValueError("ALLOWED_ORIGINS must be a JSON array.")
                value = origins
            else:
                value = [origin.strip() for origin in value.split(",")]

        # CORS compares the Origin header literally; normalize a trailing slash
        # so a configured URL origin matches the browser's slash-free Origin.
        return [
            origin.strip().rstrip("/")
            for origin in value
            if isinstance(origin, str) and origin.strip()
        ]

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_tavily(self) -> bool:
        return bool(self.tavily_api_key)

    @property
    def has_github(self) -> bool:
        return bool(self.github_token or self.github_personal_access_token)

    @property
    def github_access_token(self) -> Optional[str]:
        return self.github_token or self.github_personal_access_token

    @property
    def has_github_oauth(self) -> bool:
        return bool(
            (self.github_client_id or "").strip()
            and (self.github_client_secret or "").strip()
        )

    @property
    def has_google_oauth(self) -> bool:
        return bool(
            (self.google_client_id or "").strip()
            and (self.google_client_secret or "").strip()
        )

    @property
    def effective_apify_token(self) -> Optional[str]:
        token = (self.apify_token or self.apify_api_token or "").strip()
        if not token or token == "your_apify_api_token_here":
            return None
        return token

    @property
    def has_apify(self) -> bool:
        return bool(self.effective_apify_token)

    @property
    def has_supermemory(self) -> bool:
        return bool((self.supermemory_api_key or "").strip())

    @property
    def has_langsmith(self) -> bool:
        return bool(self.langsmith_tracing and (self.langsmith_api_key or "").strip())

    @property
    def ai_available(self) -> bool:
        return self.has_gemini

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if not self.debug and (
            len(self.jwt_secret_key) < 32
            or self.jwt_secret_key == "change-me-in-production-supersecret-key"
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a unique secret of at least 32 characters when DEBUG is false."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
