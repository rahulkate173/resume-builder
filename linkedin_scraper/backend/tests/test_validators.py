"""Tests for single LinkedIn profile URL validation and normalization."""

import pytest

from app.core.exceptions import InvalidProfileURLError
from app.services.validators import validate_single_linkedin_url


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        (
            "https://www.linkedin.com/in/yashodeep-hundiwale-609029280/",
            "https://www.linkedin.com/in/yashodeep-hundiwale-609029280",
        ),
        (
            "http://linkedin.com/in/williamhgates?trk=public_profile",
            "https://www.linkedin.com/in/williamhgates",
        ),
        (
            "www.linkedin.com/in/towhid-rahman",
            "https://www.linkedin.com/in/towhid-rahman",
        ),
        (
            "https://in.linkedin.com/in/some-user-123/en",
            "https://www.linkedin.com/in/some-user-123",
        ),
    ],
)
def test_validate_single_linkedin_url_valid(raw_url: str, expected: str) -> None:
    assert validate_single_linkedin_url(raw_url) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "https://www.linkedin.com/in/user1,https://www.linkedin.com/in/user2",
        "https://www.linkedin.com/in/user1 https://www.linkedin.com/in/user2",
        "https://www.linkedin.com/in/user1\nhttps://www.linkedin.com/in/user2",
        "https://www.linkedin.com/company/google/",
        "https://www.linkedin.com/jobs/view/12345",
        "https://www.linkedin.com/in/",
        "https://example.com/in/williamhgates",
    ],
)
def test_validate_single_linkedin_url_rejects_invalid_and_bulk(bad_url: str) -> None:
    with pytest.raises(InvalidProfileURLError):
        validate_single_linkedin_url(bad_url)
