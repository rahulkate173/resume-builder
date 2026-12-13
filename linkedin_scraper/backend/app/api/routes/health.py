"""Health check endpoints."""

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.models.profile import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse, summary="Check backend health")
async def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return service status and configuration readiness without exposing secrets."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        apify_configured=settings.has_apify_token,
        actor_id=settings.apify_actor_id,
        single_profile_only=True,
        sample_available=settings.sample_data_path.exists(),
    )
