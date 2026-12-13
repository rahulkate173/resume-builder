"""Application configuration loaded from environment variables and root .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[2]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"
BACKEND_ENV_FILE = BACKEND_ROOT / ".env"

ScraperMode = Literal[
    "Short ($4 per 1k)",
    "Profile details no email ($4 per 1k)",
    "Profile details + email ($10 per 1k)",
]


class Settings(BaseSettings):
    """Runtime settings for the FastAPI backend."""

    model_config = SettingsConfigDict(
        env_file=(str(ROOT_ENV_FILE), str(BACKEND_ENV_FILE)),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "LinkedIn Profile Scraper API"
    app_version: str = "1.0.0"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False

    apify_token: str = Field(
        default="",
        validation_alias=AliasChoices("APIFY_TOKEN", "APIFY_API_TOKEN"),
    )
    apify_actor_id: str = "LpVuK3Zozwuipa5bp"
    apify_default_mode: str = "Profile details no email ($4 per 1k)"
    apify_timeout_secs: int = Field(default=180, ge=30, le=600)

    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    cache_ttl_seconds: int = Field(default=1800, ge=0, le=86400)
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:8501",
            "http://127.0.0.1:8501",
        ]
    )

    sample_data_path: Path = PROJECT_ROOT / "EXAMPLE_dataset_linkedin-profile-scraper.json"

    @property
    def has_apify_token(self) -> bool:
        """Return True when a non-placeholder Apify token is configured."""
        token = self.apify_token.strip()
        return bool(token) and token != "your_apify_api_token_here"


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
