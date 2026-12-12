"""Apify client service for scraping a single LinkedIn profile."""

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import anyio
from apify_client import ApifyClient
from apify_client.errors import ApifyApiError

from app.core.config import Settings
from app.core.exceptions import (
    ApifyServiceError,
    ApifyTimeoutError,
    ConfigurationError,
    ProfileNotFoundError,
)
from app.models.profile import ScrapeProfileResponse
from app.services.profile_mapper import map_apify_item_to_profile
from app.services.validators import validate_single_linkedin_url

logger = logging.getLogger(__name__)


@dataclass
class _CacheEntry:
    expires_at: float
    response: ScrapeProfileResponse


class LinkedInApifyService:
    """Service that orchestrates single-profile scraping via Apify."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache: dict[tuple[str, str], _CacheEntry] = {}

    def _get_cached(self, cache_key: tuple[str, str]) -> ScrapeProfileResponse | None:
        if self._settings.cache_ttl_seconds <= 0:
            return None
        entry = self._cache.get(cache_key)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at:
            self._cache.pop(cache_key, None)
            return None
        return entry.response.model_copy(update={"cached": True})

    def _set_cached(
        self, cache_key: tuple[str, str], response: ScrapeProfileResponse
    ) -> None:
        if self._settings.cache_ttl_seconds <= 0:
            return
        self._cache[cache_key] = _CacheEntry(
            expires_at=time.monotonic() + self._settings.cache_ttl_seconds,
            response=response,
        )

    def _run_apify_actor_sync(
        self, normalized_url: str, scraper_mode: str
    ) -> tuple[str | None, dict[str, Any]]:
        """Execute Apify actor synchronously for exactly one LinkedIn URL."""
        client = ApifyClient(self._settings.apify_token)
        run_input = {
            "profileScraperMode": scraper_mode,
            "queries": [normalized_url],
        }

        logger.info(
            "Starting Apify actor %s for single profile %s (mode=%s)",
            self._settings.apify_actor_id,
            normalized_url,
            scraper_mode,
        )

        try:
            run = client.actor(self._settings.apify_actor_id).call(
                run_input=run_input,
                timeout_secs=self._settings.apify_timeout_secs,
            )
        except ApifyApiError as exc:
            logger.exception("Apify API error during actor execution")
            raise ApifyServiceError(
                "Apify API rejected or failed the scrape request.",
                details=str(exc),
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error calling Apify actor")
            raise ApifyServiceError(
                "Unexpected error communicating with Apify.",
                details=str(exc),
            ) from exc

        if not run:
            raise ApifyServiceError("Apify did not return a valid run response.")

        run_id = run.get("id")
        status = run.get("status")
        if status == "TIMED-OUT":
            raise ApifyTimeoutError(
                f"Apify run timed out after {self._settings.apify_timeout_secs}s.",
                details=f"Run ID: {run_id}",
            )
        if status and status != "SUCCEEDED":
            raise ApifyServiceError(
                f"Apify run finished with unexpected status '{status}'.",
                details=f"Run ID: {run_id}",
            )

        dataset_id = run.get("defaultDatasetId")
        if not dataset_id:
            raise ApifyServiceError(
                "Apify run completed without a defaultDatasetId.",
                details=f"Run ID: {run_id}",
            )

        items = list(client.dataset(dataset_id).iterate_items())
        if not items:
            raise ProfileNotFoundError(
                "No profile data was returned. Ensure the LinkedIn URL is valid and publicly accessible."
            )

        first_item = items[0]
        if not isinstance(first_item, dict):
            raise ApifyServiceError("Apify returned an unexpected dataset item format.")

        # Some actors embed an error field when a single profile cannot be scraped
        if first_item.get("error") and not (
            first_item.get("firstName") or first_item.get("publicIdentifier")
        ):
            raise ProfileNotFoundError(
                str(first_item.get("errorDescription") or first_item["error"])
            )

        return run_id, first_item

    async def scrape_single_profile(
        self,
        linkedin_url: str,
        *,
        scraper_mode: str | None = None,
        force_refresh: bool = False,
    ) -> ScrapeProfileResponse:
        """Validate a single URL, check cache, and scrape profile via Apify."""
        normalized_url = validate_single_linkedin_url(linkedin_url)
        mode = scraper_mode or self._settings.apify_default_mode
        cache_key = (normalized_url, mode)

        if not force_refresh:
            cached = self._get_cached(cache_key)
            if cached is not None:
                logger.info("Serving cached profile for %s", normalized_url)
                return cached

        if not self._settings.has_apify_token:
            raise ConfigurationError(
                "APIFY_TOKEN is not configured. Add a valid APIFY_TOKEN in your .env file."
            )

        run_id, raw_item = await anyio.to_thread.run_sync(
            self._run_apify_actor_sync,
            normalized_url,
            mode,
        )

        profile = map_apify_item_to_profile(raw_item)
        response = ScrapeProfileResponse(
            status="success",
            cached=False,
            is_sample=False,
            scraped_at=datetime.now(timezone.utc),
            run_id=run_id,
            scraper_mode=mode,
            profile=profile,
            raw_data=raw_item,
        )
        self._set_cached(cache_key, response)
        return response

    def load_sample_profile(self) -> ScrapeProfileResponse:
        """Load the bundled EXAMPLE_dataset_linkedin-profile-scraper.json for previewing."""
        sample_path = self._settings.sample_data_path
        if not sample_path.exists():
            raise ProfileNotFoundError(
                f"Sample dataset file not found at {sample_path.name}."
            )

        raw_content = json.loads(sample_path.read_text(encoding="utf-8"))
        if isinstance(raw_content, list):
            if not raw_content or not isinstance(raw_content[0], dict):
                raise ProfileNotFoundError("Sample dataset JSON is empty or invalid.")
            raw_item = raw_content[0]
        elif isinstance(raw_content, dict):
            raw_item = raw_content
        else:
            raise ProfileNotFoundError("Sample dataset JSON has an unsupported structure.")

        profile = map_apify_item_to_profile(raw_item)
        return ScrapeProfileResponse(
            status="success",
            cached=False,
            is_sample=True,
            scraped_at=datetime.now(timezone.utc),
            run_id="sample-preview",
            scraper_mode=self._settings.apify_default_mode,
            profile=profile,
            raw_data=raw_item,
        )
