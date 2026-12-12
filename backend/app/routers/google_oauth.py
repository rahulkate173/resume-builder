"""
backend/app/routers/google_oauth.py
Google OAuth 2.0 endpoints for sign-in and sign-up with a Google account.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.models.google_oauth import (
    GoogleLoginTokenResponse,
    GoogleOAuthCallbackRequest,
    GoogleOAuthStartRequest,
    GoogleOAuthStartResponse,
)
from app.services.google_oauth_service import (
    GoogleOAuthError,
    complete_google_login_callback,
    start_google_oauth,
)

auth_google_router = APIRouter(prefix="/api/v1/auth/google", tags=["auth"])


def _to_http_exception(exc: GoogleOAuthError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


@auth_google_router.get("/config")
async def get_google_oauth_config():
    """Public capability metadata for Google OAuth sign-in & sign-up."""
    settings = get_settings()
    login_scopes = [s for s in settings.google_oauth_login_scope.split() if s]
    return {
        "enabled": settings.has_google_oauth,
        "login_scopes": login_scopes,
        "login_explanation": (
            "Uses basic identity scopes (openid, email, profile) to verify your Google account."
        ),
    }


@auth_google_router.post("/start", response_model=GoogleOAuthStartResponse)
async def start_google_login(body: GoogleOAuthStartRequest | None = None):
    """Initiate Google OAuth sign-in flow with CSRF-protected single-use state."""
    req = body or GoogleOAuthStartRequest()
    try:
        return await start_google_oauth(
            redirect_uri=req.redirect_uri,
            next_path=req.next_path,
        )
    except GoogleOAuthError as exc:
        raise _to_http_exception(exc) from exc


@auth_google_router.post("/callback", response_model=GoogleLoginTokenResponse)
async def complete_google_login(body: GoogleOAuthCallbackRequest):
    """Exchange Google OAuth callback code for Resume Builder JWT tokens."""
    try:
        return await complete_google_login_callback(body)
    except GoogleOAuthError as exc:
        raise _to_http_exception(exc) from exc
