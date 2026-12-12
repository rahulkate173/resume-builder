"""Tests for mapping HarvestAPI LinkedIn dataset JSON into ScrapedProfile."""

import json
from pathlib import Path

from app.services.profile_mapper import map_apify_item_to_profile

SAMPLE_JSON_PATH = (
    Path(__file__).resolve().parents[2] / "EXAMPLE_dataset_linkedin-profile-scraper.json"
)


def test_map_sample_dataset_item() -> None:
    data = json.loads(SAMPLE_JSON_PATH.read_text(encoding="utf-8"))
    raw_item = data[0]

    profile = map_apify_item_to_profile(raw_item)

    assert profile.full_name == "Yashodeep Hundiwale"
    assert profile.public_identifier == "yashodeep-hundiwale-609029280"
    assert profile.headline == "Building Production Grade Backend"
    assert profile.open_to_work is True
    assert profile.connections_count == 2366
    assert profile.follower_count == 2369
    assert profile.city == "Pune"
    assert profile.country == "India"
    assert len(profile.experience) == 1
    assert profile.experience[0].company_name == "GirlScript Summer of Code"
    assert len(profile.education) == 2
    assert profile.education[0].school_name == "Savitribai Phule Pune University"
    assert len(profile.certifications) == 5
    assert len(profile.projects) == 1
    assert profile.projects[0].title == "CAT vs DOG Classification"
    assert len(profile.honors_and_awards) == 1
    assert len(profile.skills) == 50
    assert "Data Analysis" in profile.top_skills
    assert len(profile.languages) == 3
    assert len(profile.more_profiles) == 15


def test_map_sparse_profile_handles_missing_fields() -> None:
    profile = map_apify_item_to_profile(
        {
            "firstName": "Ada",
            "lastName": "Lovelace",
            "skills": ["Mathematics", {"name": "Analytical Engines", "positions": None}],
        }
    )

    assert profile.full_name == "Ada Lovelace"
    assert [s.name for s in profile.skills] == ["Mathematics", "Analytical Engines"]
    assert profile.experience == []
    assert profile.education == []
    assert profile.projects == []
