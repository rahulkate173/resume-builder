"""Single-profile LinkedIn scraping endpoints."""

from fastapi import APIRouter, Depends

from app.api.deps import get_apify_service
from app.models.profile import ScrapeProfileRequest, ScrapeProfileResponse
from app.services.apify_service import LinkedInApifyService

router = APIRouter(prefix="/profiles", tags=["Profiles"])


@router.post(
    "/scrape",
    response_model=ScrapeProfileResponse,
    summary="Scrape a single LinkedIn profile",
    description=(
        "Scrapes exactly one LinkedIn profile URL using the configured Apify actor "
        "and returns structured profile details plus raw JSON."
    ),
)
async def scrape_profile(
    payload: ScrapeProfileRequest,
    service: LinkedInApifyService = Depends(get_apify_service),
) -> ScrapeProfileResponse:
    """Validate and scrape one LinkedIn profile at a time."""
    return await service.scrape_single_profile(
        payload.linkedin_url,
        scraper_mode=payload.profile_scraper_mode,
        force_refresh=payload.force_refresh,
    )


@router.get(
    "/sample",
    response_model=ScrapeProfileResponse,
    summary="Load bundled sample profile",
    description="Returns the local EXAMPLE_dataset_linkedin-profile-scraper.json mapped to the API schema.",
)
async def get_sample_profile(
    service: LinkedInApifyService = Depends(get_apify_service),
) -> ScrapeProfileResponse:
    """Load the example dataset profile without calling Apify."""
    return service.load_sample_profile()
