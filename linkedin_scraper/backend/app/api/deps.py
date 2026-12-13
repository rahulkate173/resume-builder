"""FastAPI dependencies and route modules."""

from fastapi import Request

from app.services.apify_service import LinkedInApifyService


def get_apify_service(request: Request) -> LinkedInApifyService:
    """Retrieve the shared LinkedInApifyService stored on app state."""
    return request.app.state.apify_service
