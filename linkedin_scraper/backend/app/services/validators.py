"""Validation and normalization for single LinkedIn profile URLs."""

import re
from urllib.parse import urlparse

from app.core.exceptions import InvalidProfileURLError

_MULTI_INPUT_DELIMITERS = (",", ";", "\n", "\r", "\t", " ")
_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9\-_.%]+$")


def validate_single_linkedin_url(raw_url: str) -> str:
    """Validate and normalize a single LinkedIn `/in/<handle>` profile URL.

    Rejects bulk inputs, non-LinkedIn domains, and non-profile LinkedIn pages.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise InvalidProfileURLError("LinkedIn profile URL cannot be empty.")

    if any(delim in cleaned for delim in _MULTI_INPUT_DELIMITERS):
        raise InvalidProfileURLError(
            "Only one LinkedIn profile URL can be scraped at a time. "
            "Remove extra spaces, commas, or additional URLs."
        )

    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    parsed = urlparse(candidate)

    if parsed.scheme not in {"http", "https"}:
        raise InvalidProfileURLError(
            "URL must use http or https (e.g. https://www.linkedin.com/in/username)."
        )

    host = (parsed.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        raise InvalidProfileURLError(
            "URL must belong to linkedin.com (e.g. https://www.linkedin.com/in/username)."
        )

    path_segments = [seg for seg in parsed.path.split("/") if seg]
    if len(path_segments) < 2 or path_segments[0].lower() != "in":
        raise InvalidProfileURLError(
            "URL must point to an individual LinkedIn profile path '/in/<username>'."
        )

    if len(path_segments) > 2 and path_segments[2].lower() not in {"en", "de", "fr", "es"}:
        # Subpaths like /in/username/details/experience/ are not clean profile roots
        raise InvalidProfileURLError(
            "Please provide the main profile URL (https://www.linkedin.com/in/<username>)."
        )

    slug = path_segments[1].strip()
    if not slug or not _SLUG_PATTERN.match(slug):
        raise InvalidProfileURLError("Invalid LinkedIn profile handle in URL.")

    return f"https://www.linkedin.com/in/{slug}"
