"""Request and response schemas for the LinkedIn Profile Scraper API."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ALLOWED_SCRAPER_MODES = (
    "Profile details no email ($4 per 1k)",
    "Profile details + email ($10 per 1k)",
    "Short ($4 per 1k)",
)


class ScrapeProfileRequest(BaseModel):
    """Request payload for scraping a single LinkedIn profile."""

    model_config = ConfigDict(str_strip_whitespace=True)

    linkedin_url: str = Field(
        ...,
        min_length=10,
        max_length=500,
        description="Single LinkedIn public profile URL (e.g. https://www.linkedin.com/in/williamhgates).",
        examples=["https://www.linkedin.com/in/yashodeep-hundiwale-609029280/"],
    )
    profile_scraper_mode: Literal[
        "Profile details no email ($4 per 1k)",
        "Profile details + email ($10 per 1k)",
        "Short ($4 per 1k)",
    ] = Field(
        default="Profile details no email ($4 per 1k)",
        description="HarvestAPI LinkedIn scraper mode.",
    )
    force_refresh: bool = Field(
        default=False,
        description="Bypass in-memory cache and trigger a fresh Apify actor run.",
    )


class ExperienceItem(BaseModel):
    """Work or contributor experience entry."""

    position: str | None = None
    company_name: str | None = None
    company_linkedin_url: str | None = None
    company_logo_url: str | None = None
    employment_type: str | None = None
    workplace_type: str | None = None
    location: str | None = None
    duration: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str | None = None
    skills: list[str] = Field(default_factory=list)


class EducationItem(BaseModel):
    """Academic education entry."""

    school_name: str | None = None
    school_linkedin_url: str | None = None
    school_logo_url: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    period: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    grade: str | None = None
    insights: str | None = None
    description: str | None = None
    skills: list[str] = Field(default_factory=list)


class CertificationItem(BaseModel):
    """License or certification entry."""

    title: str | None = None
    issued_by: str | None = None
    issued_at: str | None = None
    link: str | None = None
    credential_id: str | None = None
    issued_by_link: str | None = None
    issued_by_logo_url: str | None = None


class ProjectItem(BaseModel):
    """Project entry."""

    title: str | None = None
    duration: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str | None = None
    url: str | None = None


class AwardItem(BaseModel):
    """Honor or award entry."""

    title: str | None = None
    issued_by: str | None = None
    issued_at: str | None = None
    description: str | None = None
    associated_with: str | None = None


class CourseItem(BaseModel):
    """Completed course entry."""

    title: str | None = None
    number: str | None = None
    associated_with: str | None = None


class SkillItem(BaseModel):
    """Skill entry with optional endorsement/position associations."""

    name: str
    positions: list[str] = Field(default_factory=list)


class LanguageItem(BaseModel):
    """Spoken/written language entry."""

    name: str
    proficiency: str | None = None


class PublicationItem(BaseModel):
    """Publication entry."""

    title: str | None = None
    publisher: str | None = None
    published_at: str | None = None
    description: str | None = None
    url: str | None = None


class PatentItem(BaseModel):
    """Patent entry."""

    title: str | None = None
    patent_number: str | None = None
    issued_at: str | None = None
    description: str | None = None
    url: str | None = None


class VolunteeringItem(BaseModel):
    """Volunteering experience entry."""

    role: str | None = None
    organization: str | None = None
    cause: str | None = None
    duration: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str | None = None


class RecommendationItem(BaseModel):
    """Received or given recommendation."""

    author_name: str | None = None
    author_headline: str | None = None
    author_url: str | None = None
    relationship: str | None = None
    text: str | None = None


class FeaturedSlide(BaseModel):
    """Featured section item."""

    title: str | None = None
    subtitle: str | None = None
    description: str | None = None
    url: str | None = None
    image_url: str | None = None


class InterestElement(BaseModel):
    """Single interest item (voice, company, school, etc.)."""

    title: str | None = None
    subtitle: str | None = None
    caption: str | None = None
    link: str | None = None
    image_url: str | None = None


class InterestGroup(BaseModel):
    """Grouped interests (Top Voices, Companies, Groups, etc.)."""

    interest_name: str
    elements: list[InterestElement] = Field(default_factory=list)


class RelatedProfile(BaseModel):
    """Related profile listed under People Also Viewed / More Profiles."""

    id: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    position: str | None = None
    public_identifier: str | None = None
    linkedin_url: str | None = None


class OpenToWorkInfo(BaseModel):
    """Open to work preferences."""

    visibility: str | None = None
    locations: list[str] = Field(default_factory=list)
    more_locations: int | None = None
    workplace_types: list[str] = Field(default_factory=list)
    description: str | None = None
    details_url: str | None = None


class ScrapedProfile(BaseModel):
    """Normalized LinkedIn profile representation."""

    id: str | None = None
    public_identifier: str | None = None
    linkedin_url: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    full_name: str
    pronoun: str | None = None
    headline: str | None = None
    about: str | None = None
    emails: list[str] = Field(default_factory=list)
    industry: str | None = None

    open_to_work: bool = False
    hiring: bool = False
    premium: bool = False
    influencer: bool = False
    creator: bool = False
    verified: bool = False

    connections_count: int | None = None
    follower_count: int | None = None
    registered_at: str | None = None

    location_text: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    country_code: str | None = None

    profile_picture_url: str | None = None
    cover_picture_url: str | None = None

    open_to_work_card: OpenToWorkInfo | None = None
    top_skills: list[str] = Field(default_factory=list)
    skills: list[SkillItem] = Field(default_factory=list)
    experience: list[ExperienceItem] = Field(default_factory=list)
    education: list[EducationItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    certifications: list[CertificationItem] = Field(default_factory=list)
    honors_and_awards: list[AwardItem] = Field(default_factory=list)
    courses: list[CourseItem] = Field(default_factory=list)
    languages: list[LanguageItem] = Field(default_factory=list)
    publications: list[PublicationItem] = Field(default_factory=list)
    patents: list[PatentItem] = Field(default_factory=list)
    volunteering: list[VolunteeringItem] = Field(default_factory=list)
    received_recommendations: list[RecommendationItem] = Field(default_factory=list)
    given_recommendations: list[RecommendationItem] = Field(default_factory=list)
    organizations: list[dict[str, Any]] = Field(default_factory=list)
    causes: list[str] = Field(default_factory=list)
    featured: list[FeaturedSlide] = Field(default_factory=list)
    interests: list[InterestGroup] = Field(default_factory=list)
    more_profiles: list[RelatedProfile] = Field(default_factory=list)
    section_totals: dict[str, int] = Field(default_factory=dict)


class ScrapeProfileResponse(BaseModel):
    """API response wrapping normalized profile data and raw Apify output."""

    status: str = "success"
    cached: bool = False
    is_sample: bool = False
    scraped_at: datetime
    run_id: str | None = None
    scraper_mode: str
    profile: ScrapedProfile
    raw_data: dict[str, Any]


class HealthResponse(BaseModel):
    """Backend service health status."""

    status: str
    service: str
    version: str
    apify_configured: bool
    actor_id: str
    single_profile_only: bool = True
    sample_available: bool = False
