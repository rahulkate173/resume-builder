"""
backend/app/services/linkedin_scraper_service.py
Integrates the standalone `linkedin_scraper` module into Resume Builder.
Validates a single LinkedIn `/in/<handle>` URL, runs the Apify LinkedIn scraper
(using `linkedin_scraper`'s validators, mapper, and actor config), extracts only
resume-relevant sections, and merges them cleanly into the user's profile.
"""

from __future__ import annotations

import importlib
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

import httpx
from dotenv import dotenv_values

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRAPER_DIR = _REPO_ROOT / "linkedin_scraper"
_SCRAPER_BACKEND_DIR = _SCRAPER_DIR / "backend"
_APIFY_API_BASE = "https://api.apify.com/v2"

_LOADER_LOCK = threading.Lock()
_LOADED_SCRAPER: Optional[dict[str, Any]] = None
_CACHE_LOCK = threading.Lock()
_SCRAPE_CACHE: dict[tuple[str, str], "_ScrapeCacheEntry"] = {}


@dataclass
class _ScrapeCacheEntry:
    expires_at: float
    scraped_profile: Any
    cached_at: datetime


class LinkedInScraperError(Exception):
    """Structured error surfaced cleanly by profile LinkedIn routes."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _load_scraper_modules() -> dict[str, Any]:
    """
    Import `linkedin_scraper/backend/app` modules in an isolated `app` namespace
    so `app.*` imports inside `linkedin_scraper` do not collide with `backend/app`.
    """
    global _LOADED_SCRAPER
    if _LOADED_SCRAPER is not None:
        return _LOADED_SCRAPER

    with _LOADER_LOCK:
        if _LOADED_SCRAPER is not None:
            return _LOADED_SCRAPER

        if not _SCRAPER_BACKEND_DIR.exists():
            raise LinkedInScraperError(
                503,
                "scraper_unavailable",
                "The linkedin_scraper module directory was not found.",
            )

        saved_app_modules = {
            k: v
            for k, v in list(sys.modules.items())
            if k == "app" or k.startswith("app.")
        }
        scraper_path_str = str(_SCRAPER_BACKEND_DIR)
        added_path = False

        try:
            for k in list(saved_app_modules.keys()):
                sys.modules.pop(k, None)

            if scraper_path_str not in sys.path:
                sys.path.insert(0, scraper_path_str)
                added_path = True

            pkg = ModuleType("app")
            pkg.__path__ = [str(_SCRAPER_BACKEND_DIR / "app")]  # type: ignore[attr-defined]
            sys.modules["app"] = pkg

            exceptions_mod = importlib.import_module("app.core.exceptions")
            config_mod = importlib.import_module("app.core.config")
            models_mod = importlib.import_module("app.models.profile")
            validators_mod = importlib.import_module("app.services.validators")
            mapper_mod = importlib.import_module("app.services.profile_mapper")

            _LOADED_SCRAPER = {
                "exceptions": exceptions_mod,
                "config": config_mod,
                "models": models_mod,
                "validators": validators_mod,
                "mapper": mapper_mod,
            }
            return _LOADED_SCRAPER
        finally:
            for k in list(sys.modules.keys()):
                if k == "app" or k.startswith("app."):
                    sys.modules.pop(k, None)
            sys.modules.update(saved_app_modules)
            if added_path and scraper_path_str in sys.path:
                sys.path.remove(scraper_path_str)


def _resolve_apify_token() -> Optional[str]:
    settings = get_settings()
    if settings.effective_apify_token:
        return settings.effective_apify_token

    for env_key in ("APIFY_TOKEN", "APIFY_API_TOKEN"):
        raw = (os.environ.get(env_key) or "").strip()
        if raw and raw != "your_apify_api_token_here":
            return raw

    for candidate in (_SCRAPER_DIR / ".env", _SCRAPER_BACKEND_DIR / ".env"):
        if candidate.exists():
            values = dotenv_values(candidate)
            for env_key in ("APIFY_TOKEN", "APIFY_API_TOKEN"):
                raw = str(values.get(env_key) or "").strip()
                if raw and raw != "your_apify_api_token_here":
                    return raw
    return None


def is_linkedin_scraper_configured() -> bool:
    return bool(_resolve_apify_token())


def validate_linkedin_profile_url(raw_url: str) -> str:
    modules = _load_scraper_modules()
    validators_mod = modules["validators"]
    exceptions_mod = modules["exceptions"]
    try:
        return validators_mod.validate_single_linkedin_url(raw_url)
    except exceptions_mod.InvalidProfileURLError as exc:
        raise LinkedInScraperError(400, "invalid_linkedin_url", exc.message) from exc


def _split_description_bullets(text: Optional[str]) -> list[str]:
    if not text:
        return []
    cleaned = str(text).replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    raw_lines = [line.strip() for line in cleaned.split("\n") if line.strip()]
    if len(raw_lines) == 1:
        single = raw_lines[0]
        if "•" in single:
            raw_lines = [part.strip() for part in single.split("•") if part.strip()]

    bullets: list[str] = []
    for line in raw_lines:
        stripped = re.sub(r"^[\-\*\u2022\u2023\u25E6]+\s*", "", line).strip()
        if stripped:
            bullets.append(stripped)
    return bullets


def _format_duration(
    duration: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
    period: Optional[str] = None,
) -> str:
    if period and str(period).strip():
        return str(period).strip()
    start = (start_date or "").strip()
    end = (end_date or "").strip()
    if start and end:
        return f"{start} – {end}"
    if start:
        return f"{start} – Present"
    return (duration or "").strip()


def _dedupe_skills(raw_skills: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for skill in raw_skills:
        cleaned = str(skill or "").strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(cleaned)
    return ordered


def extract_resume_fields_from_scraped(scraped: Any, normalized_url: str) -> dict[str, Any]:
    """
    Extract ONLY resume-relevant fields from a `ScrapedProfile` object,
    discarding LinkedIn social/media noise (connections, followers, interests,
    related profiles, images, OpenToWork metadata, etc.).
    """
    handle = normalized_url.rstrip("/").split("/")[-1]
    public_id = (getattr(scraped, "public_identifier", None) or handle or "").strip()

    raw_name = (getattr(scraped, "full_name", None) or "").strip()
    full_name = "" if raw_name.lower() == "linkedin member" else raw_name

    location = (getattr(scraped, "location_text", None) or "").strip()
    if not location:
        location = ", ".join(
            part.strip()
            for part in (
                getattr(scraped, "city", None) or "",
                getattr(scraped, "state", None) or "",
                getattr(scraped, "country", None) or "",
            )
            if part and str(part).strip()
        )

    emails = [e.strip() for e in (getattr(scraped, "emails", None) or []) if isinstance(e, str) and e.strip()]
    email = emails[0] if emails else ""

    about = (getattr(scraped, "about", None) or "").strip()
    headline = (getattr(scraped, "headline", None) or "").strip()
    professional_summary = about or headline

    experience: list[dict[str, Any]] = []
    for item in getattr(scraped, "experience", None) or []:
        company = (getattr(item, "company_name", None) or "").strip()
        role = (getattr(item, "position", None) or "").strip()
        if not company and not role:
            continue
        duration = _format_duration(
            getattr(item, "duration", None),
            getattr(item, "start_date", None),
            getattr(item, "end_date", None),
        )
        loc = (
            (getattr(item, "location", None) or "").strip()
            or (getattr(item, "workplace_type", None) or "").strip()
        )
        bullets = _split_description_bullets(getattr(item, "description", None))
        experience.append(
            {
                "company": company,
                "role": role,
                "duration": duration,
                "location": loc,
                "bullets": bullets,
            }
        )

    education: list[dict[str, Any]] = []
    for item in getattr(scraped, "education", None) or []:
        institution = (getattr(item, "school_name", None) or "").strip()
        degree = (getattr(item, "degree", None) or "").strip()
        field = (getattr(item, "field_of_study", None) or "").strip()
        if not institution and not degree:
            continue
        duration = _format_duration(
            None,
            getattr(item, "start_date", None),
            getattr(item, "end_date", None),
            period=getattr(item, "period", None),
        )
        gpa = (getattr(item, "grade", None) or "").strip()
        edu_bullets: list[str] = []
        insights = (getattr(item, "insights", None) or "").strip()
        if insights:
            edu_bullets.append(insights)
        edu_bullets.extend(_split_description_bullets(getattr(item, "description", None)))
        education.append(
            {
                "institution": institution,
                "degree": degree,
                "field": field,
                "duration": duration,
                "gpa": gpa,
                "bullets": edu_bullets,
            }
        )

    projects: list[dict[str, Any]] = []
    for item in getattr(scraped, "projects", None) or []:
        name = (getattr(item, "title", None) or "").strip()
        if not name:
            continue
        duration = _format_duration(
            getattr(item, "duration", None),
            getattr(item, "start_date", None),
            getattr(item, "end_date", None),
        )
        bullets = _split_description_bullets(getattr(item, "description", None))
        link = (getattr(item, "url", None) or "").strip()
        projects.append(
            {
                "name": name,
                "tech_stack": "",
                "duration": duration,
                "bullets": bullets,
                "link": link,
            }
        )

    certifications: list[dict[str, Any]] = []
    for item in getattr(scraped, "certifications", None) or []:
        name = (getattr(item, "title", None) or "").strip()
        if not name:
            continue
        certifications.append(
            {
                "name": name,
                "issuer": (getattr(item, "issued_by", None) or "").strip(),
                "date": (getattr(item, "issued_at", None) or "").strip(),
                "link": (getattr(item, "link", None) or "").strip(),
            }
        )

    achievements: list[dict[str, Any]] = []
    for item in getattr(scraped, "honors_and_awards", None) or []:
        title = (getattr(item, "title", None) or "").strip()
        if not title:
            continue
        parts = [
            p
            for p in (
                (getattr(item, "description", None) or "").strip(),
                f"Issued by {item.issued_by.strip()}" if getattr(item, "issued_by", None) else "",
                (getattr(item, "issued_at", None) or "").strip(),
                (getattr(item, "associated_with", None) or "").strip(),
            )
            if p
        ]
        achievements.append({"title": title, "description": " · ".join(parts)})

    for item in getattr(scraped, "publications", None) or []:
        title = (getattr(item, "title", None) or "").strip()
        if not title:
            continue
        parts = [
            p
            for p in (
                (getattr(item, "publisher", None) or "").strip(),
                (getattr(item, "published_at", None) or "").strip(),
                (getattr(item, "description", None) or "").strip(),
            )
            if p
        ]
        achievements.append({"title": f"Publication: {title}", "description": " · ".join(parts)})

    for item in getattr(scraped, "patents", None) or []:
        title = (getattr(item, "title", None) or "").strip()
        if not title:
            continue
        parts = [
            p
            for p in (
                (getattr(item, "patent_number", None) or "").strip(),
                (getattr(item, "issued_at", None) or "").strip(),
                (getattr(item, "description", None) or "").strip(),
            )
            if p
        ]
        achievements.append({"title": f"Patent: {title}", "description": " · ".join(parts)})

    raw_skills: list[str] = list(getattr(scraped, "top_skills", None) or [])
    for skill_item in getattr(scraped, "skills", None) or []:
        name = getattr(skill_item, "name", None)
        if name:
            raw_skills.append(name)
    for exp_item in getattr(scraped, "experience", None) or []:
        raw_skills.extend(getattr(exp_item, "skills", None) or [])
    skills = _dedupe_skills(raw_skills)

    featured_posts: list[dict[str, Any]] = []
    for slide in getattr(scraped, "featured", None) or []:
        title = (getattr(slide, "title", None) or "").strip()
        subtitle = (getattr(slide, "subtitle", None) or "").strip()
        description = (getattr(slide, "description", None) or "").strip()
        url = (getattr(slide, "url", None) or "").strip()
        if not (title or subtitle or description or url):
            continue
        featured_posts.append(
            {
                "title": title or subtitle or "Featured LinkedIn Post",
                "subtitle": subtitle if title else "",
                "description": description,
                "url": url,
            }
        )

    return {
        "full_name": full_name,
        "location": location,
        "email": email,
        "linkedin": normalized_url,
        "linkedin_username": public_id,
        "professional_summary": professional_summary,
        "experience": experience,
        "education": education,
        "projects": projects,
        "certifications": certifications,
        "achievements": achievements,
        "featured_posts": featured_posts,
        "skills": skills,
    }


def _merge_dict_entries(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    key_fn: Any,
) -> list[dict[str, Any]]:
    merged = [dict(item) for item in existing if isinstance(item, dict)]
    seen = {key_fn(item) for item in merged}
    for item in incoming:
        key = key_fn(item)
        if key not in seen:
            seen.add(key)
            merged.append(dict(item))
    return merged


def merge_linkedin_data_into_profile(
    existing_profile: Optional[dict[str, Any]],
    imported: dict[str, Any],
    *,
    merge: bool = True,
) -> tuple[dict[str, Any], dict[str, int]]:
    """
    Merge resume-relevant LinkedIn sections into an existing user profile without
    clobbering manual edits or GitHub projects.
    """
    existing = existing_profile or {}
    update: dict[str, Any] = {
        "linkedin": imported["linkedin"],
        "linkedin_username": imported["linkedin_username"],
    }

    for scalar in ("full_name", "location", "email", "professional_summary"):
        incoming_val = (imported.get(scalar) or "").strip()
        current_val = (existing.get(scalar) or "").strip()
        if incoming_val and (not merge or not current_val):
            update[scalar] = incoming_val

    if merge:
        update["experience"] = _merge_dict_entries(
            existing.get("experience") or [],
            imported["experience"],
            lambda e: (
                (e.get("company") or "").strip().lower(),
                (e.get("role") or "").strip().lower(),
                (e.get("duration") or "").strip().lower(),
            ),
        )
        update["education"] = _merge_dict_entries(
            existing.get("education") or [],
            imported["education"],
            lambda e: (
                (e.get("institution") or "").strip().lower(),
                (e.get("degree") or "").strip().lower(),
                (e.get("field") or "").strip().lower(),
            ),
        )
        update["projects"] = _merge_dict_entries(
            existing.get("projects") or [],
            imported["projects"],
            lambda p: (
                (p.get("name") or "").strip().lower(),
                (p.get("link") or "").strip().lower(),
            ),
        )
        update["certifications"] = _merge_dict_entries(
            existing.get("certifications") or [],
            imported["certifications"],
            lambda c: (
                (c.get("name") or "").strip().lower(),
                (c.get("issuer") or "").strip().lower(),
            ),
        )
        update["achievements"] = _merge_dict_entries(
            existing.get("achievements") or [],
            imported["achievements"],
            lambda a: (a.get("title") or "").strip().lower(),
        )
        update["featured_posts"] = _merge_dict_entries(
            existing.get("featured_posts") or [],
            imported["featured_posts"],
            lambda f: (
                (f.get("url") or "").strip().lower(),
                (f.get("title") or "").strip().lower(),
            ),
        )
        update["skills"] = _dedupe_skills(
            list(existing.get("skills") or []) + list(imported["skills"])
        )
    else:
        for field in (
            "experience",
            "education",
            "projects",
            "certifications",
            "achievements",
            "featured_posts",
            "skills",
        ):
            update[field] = imported[field]

    counts = {
        "experience": len(imported["experience"]),
        "education": len(imported["education"]),
        "projects": len(imported["projects"]),
        "certifications": len(imported["certifications"]),
        "achievements": len(imported["achievements"]),
        "featured_posts": len(imported["featured_posts"]),
        "skills": len(imported["skills"]),
    }
    return update, counts


async def _run_apify_linkedin_actor(
    *,
    normalized_url: str,
    mode: str,
    token: str,
    actor_id: str,
    timeout_secs: int,
    client_cls: Any = None,
) -> dict[str, Any]:
    effective_client = client_cls or httpx.AsyncClient
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    run_payload = {
        "profileScraperMode": mode,
        "queries": [normalized_url],
    }

    try:
        async with effective_client(
            timeout=float(timeout_secs) + 20.0,
            headers=headers,
        ) as client:
            run_resp = await client.post(
                f"{_APIFY_API_BASE}/acts/{actor_id}/runs",
                params={"waitForFinish": timeout_secs},
                json=run_payload,
            )
            if run_resp.status_code in (401, 403):
                raise LinkedInScraperError(
                    502,
                    "apify_auth_failed",
                    "Apify API rejected the configured APIFY_TOKEN.",
                )
            if run_resp.status_code == 402:
                raise LinkedInScraperError(
                    502,
                    "apify_quota_exceeded",
                    "Apify account credits or usage limits were exceeded.",
                )
            if run_resp.status_code >= 400:
                raise LinkedInScraperError(
                    502,
                    "apify_run_failed",
                    f"Apify returned HTTP {run_resp.status_code} when starting the LinkedIn scraper.",
                )

            run_json = run_resp.json()
            run_data = run_json.get("data") if isinstance(run_json, dict) else None
            if not isinstance(run_data, dict):
                raise LinkedInScraperError(
                    502,
                    "apify_invalid_response",
                    "Apify returned an unexpected run response.",
                )

            status = run_data.get("status")
            if status == "TIMED-OUT":
                raise LinkedInScraperError(
                    504,
                    "apify_timeout",
                    f"LinkedIn scrape timed out after {timeout_secs}s. Please try again.",
                )
            if status and status != "SUCCEEDED":
                raise LinkedInScraperError(
                    502,
                    "apify_run_failed",
                    f"LinkedIn scraper run finished with status '{status}'.",
                )

            dataset_id = run_data.get("defaultDatasetId")
            if not dataset_id:
                raise LinkedInScraperError(
                    502,
                    "apify_invalid_response",
                    "Apify run completed without a dataset ID.",
                )

            items_resp = await client.get(
                f"{_APIFY_API_BASE}/datasets/{dataset_id}/items",
                params={"format": "json"},
            )
            if items_resp.status_code >= 400:
                raise LinkedInScraperError(
                    502,
                    "apify_dataset_failed",
                    f"Failed to read scraped LinkedIn dataset (HTTP {items_resp.status_code}).",
                )
            items = items_resp.json()
    except LinkedInScraperError:
        raise
    except httpx.RequestError as exc:
        raise LinkedInScraperError(
            502,
            "apify_unreachable",
            "Could not reach Apify to scrape the LinkedIn profile.",
        ) from exc
    except ValueError as exc:
        raise LinkedInScraperError(
            502,
            "apify_invalid_response",
            "Apify returned invalid JSON.",
        ) from exc

    if not isinstance(items, list) or not items:
        raise LinkedInScraperError(
            404,
            "profile_not_found",
            "No LinkedIn profile data was returned. Check that the profile URL is public and valid.",
        )

    first_item = items[0]
    if not isinstance(first_item, dict):
        raise LinkedInScraperError(
            502,
            "apify_invalid_response",
            "Apify returned an unexpected dataset item format.",
        )

    if first_item.get("error") and not (
        first_item.get("firstName") or first_item.get("publicIdentifier")
    ):
        raise LinkedInScraperError(
            404,
            "profile_not_found",
            str(first_item.get("errorDescription") or first_item["error"]),
        )

    return first_item


async def scrape_linkedin_profile_for_resume(
    linkedin_url: str,
    *,
    force_refresh: bool = False,
    client_cls: Any = None,
) -> tuple[str, dict[str, Any], bool, datetime]:
    """
    Validate a LinkedIn profile URL, invoke the `linkedin_scraper` pipeline,
    and return `(normalized_url, resume_fields, cached, scraped_at)`.
    """
    normalized_url = validate_linkedin_profile_url(linkedin_url)
    modules = _load_scraper_modules()
    scraper_cfg = modules["config"].get_settings()
    mapper_mod = modules["mapper"]

    settings = get_settings()
    mode = settings.apify_linkedin_mode or scraper_cfg.apify_default_mode
    actor_id = settings.apify_linkedin_actor_id or scraper_cfg.apify_actor_id
    timeout_secs = settings.apify_linkedin_timeout_secs or scraper_cfg.apify_timeout_secs
    cache_ttl = settings.linkedin_scraper_cache_ttl_seconds
    cache_key = (normalized_url, mode)

    if not force_refresh and cache_ttl > 0:
        with _CACHE_LOCK:
            entry = _SCRAPE_CACHE.get(cache_key)
            if entry is not None:
                if time.monotonic() < entry.expires_at:
                    imported = extract_resume_fields_from_scraped(
                        entry.scraped_profile, normalized_url
                    )
                    return normalized_url, imported, True, entry.cached_at
                _SCRAPE_CACHE.pop(cache_key, None)

    token = _resolve_apify_token()
    if not token:
        raise LinkedInScraperError(
            503,
            "apify_not_configured",
            "APIFY_TOKEN is not configured. Add APIFY_TOKEN to backend/.env or linkedin_scraper/.env.",
        )

    raw_item = await _run_apify_linkedin_actor(
        normalized_url=normalized_url,
        mode=mode,
        token=token,
        actor_id=actor_id,
        timeout_secs=timeout_secs,
        client_cls=client_cls,
    )
    scraped_profile = mapper_mod.map_apify_item_to_profile(raw_item)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if cache_ttl > 0:
        with _CACHE_LOCK:
            _SCRAPE_CACHE[cache_key] = _ScrapeCacheEntry(
                expires_at=time.monotonic() + cache_ttl,
                scraped_profile=scraped_profile,
                cached_at=now,
            )

    imported = extract_resume_fields_from_scraped(scraped_profile, normalized_url)
    return normalized_url, imported, False, now


def clear_linkedin_scrape_cache() -> None:
    with _CACHE_LOCK:
        _SCRAPE_CACHE.clear()
