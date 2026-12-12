"""
backend/app/models/google_oauth.py
Pydantic v2 schemas for Google OAuth 2.0 sign-in / sign-up.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class GoogleOAuthStartRequest(BaseModel):
    redirect_uri: Optional[str] = Field(default=None, max_length=512)
    next_path: Optional[str] = Field(default=None, max_length=200)


class GoogleOAuthStartResponse(BaseModel):
    authorize_url: str
    state: str
    requested_scopes: list[str]
    scope_explanation: str


class GoogleOAuthCallbackRequest(BaseModel):
    code: Optional[str] = Field(default=None, max_length=512)
    state: str = Field(..., min_length=8, max_length=512)
    error: Optional[str] = Field(default=None, max_length=120)
    error_description: Optional[str] = Field(default=None, max_length=512)


class GoogleLoginTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    is_new_user: bool = False
    google_email: str = ""
    name: str = ""
    next_path: str = "/dashboard"
