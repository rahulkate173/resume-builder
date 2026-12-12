"""
backend/app/services/google_oauth_service.py
Secure Google OAuth 2.0 (OpenID Connect) login and signup with single-use
CSRF state protection, redirect URI allowlisting, and verified email linking.
"""

from __future__ import annotations

import hashlib
import re
import secrets as py_secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode, urlparse

import httpx

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, create_refresh_token
from app.models.google_oauth import (
    GoogleLoginTokenResponse,
    GoogleOAuthCallbackRequest,
    GoogleOAuthStartResponse,
)
from app.models.profile import UserProfile

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

_SAFE_NEXT_PREFIXES = (
    "/dashboard",
    "/profile",
    "/jd-resume",
    "/upload-resume",
    "/secrets",
    "/editor",
)


class GoogleOAuthError(Exception):
    """Structured error surfaced cleanly by Google OAuth routes."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_scopes(raw_scope: str | list[str] | None) -> list[str]:
    if not raw_scope:
        return []
    raw_items = raw_scope if isinstance(raw_scope, list) else re.split(r"[\s,]+", str(raw_scope))
    seen: list[str] = []
    for item in raw_items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _validate_redirect_uri(redirect_uri: Optional[str]) -> str:
    settings = get_settings()
    configured = (settings.google_oauth_redirect_uri or "").strip()
    if configured:
        if redirect_uri and redirect_uri.strip() != configured:
            raise GoogleOAuthError(
                400,
                "invalid_redirect_uri",
                "Redirect URI does not match the configured Google OAuth callback URL.",
            )
        return configured

    candidate = (redirect_uri or "").strip()
    if not candidate:
        default_origin = (
            settings.allowed_origins[0]
            if settings.allowed_origins
            else "http://localhost:5173"
        )
        return f"{default_origin.rstrip('/')}/auth/google/callback"

    parsed = urlparse(candidate)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.fragment
        or parsed.path != "/auth/google/callback"
    ):
        raise GoogleOAuthError(
            400,
            "invalid_redirect_uri",
            "Invalid Google OAuth redirect URI.",
        )

    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    allowed = {o.rstrip("/") for o in settings.allowed_origins}
    if origin not in allowed:
        raise GoogleOAuthError(
            400,
            "invalid_redirect_uri",
            "Redirect URI origin is not in ALLOWED_ORIGINS.",
        )
    return candidate


def _sanitize_next_path(next_path: Optional[str]) -> str:
    default_path = "/dashboard"
    if not next_path:
        return default_path
    cleaned = next_path.strip()
    if (
        not cleaned.startswith("/")
        or cleaned.startswith("//")
        or "\\" in cleaned
        or "://" in cleaned
    ):
        return default_path
    if not any(
        cleaned == prefix or cleaned.startswith(f"{prefix}/")
        for prefix in _SAFE_NEXT_PREFIXES
    ):
        return default_path
    return cleaned


def _scope_explanation(scopes: list[str]) -> str:
    scope_str = ", ".join(scopes) if scopes else "openid, email, profile"
    return (
        f"Uses basic identity scopes ({scope_str}) to verify your Google account and email. "
        "Does not access Gmail, Drive, or Calendar."
    )


async def start_google_oauth(
    *,
    redirect_uri: Optional[str] = None,
    next_path: Optional[str] = None,
) -> GoogleOAuthStartResponse:
    settings = get_settings()
    if not settings.has_google_oauth:
        raise GoogleOAuthError(
            503,
            "oauth_not_configured",
            "Google OAuth is not configured on the server (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET).",
        )

    validated_redirect = _validate_redirect_uri(redirect_uri)
    safe_next = _sanitize_next_path(next_path)
    requested_scopes = _parse_scopes(settings.google_oauth_login_scope) or [
        "openid",
        "email",
        "profile",
    ]

    state = py_secrets.token_urlsafe(32)
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = _utcnow()
    expires_at = now + timedelta(seconds=max(60, settings.google_oauth_state_ttl_seconds))

    db = get_db()
    await db.google_oauth_states.insert_one(
        {
            "state_hash": state_hash,
            "redirect_uri": validated_redirect,
            "next_path": safe_next,
            "requested_scopes": requested_scopes,
            "consumed": False,
            "created_at": now,
            "expires_at": expires_at,
        }
    )

    params: dict[str, str] = {
        "client_id": settings.google_client_id or "",
        "redirect_uri": validated_redirect,
        "response_type": "code",
        "scope": " ".join(requested_scopes),
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }

    return GoogleOAuthStartResponse(
        authorize_url=f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}",
        state=state,
        requested_scopes=requested_scopes,
        scope_explanation=_scope_explanation(requested_scopes),
    )


async def _consume_oauth_state(state: str) -> dict[str, Any]:
    if not state or len(state.strip()) < 8:
        raise GoogleOAuthError(400, "invalid_state", "Missing or invalid OAuth state.")

    db = get_db()
    state_hash = hashlib.sha256(state.strip().encode("utf-8")).hexdigest()
    record = await db.google_oauth_states.find_one({"state_hash": state_hash})
    if not record:
        raise GoogleOAuthError(
            400,
            "invalid_state",
            "Invalid or expired OAuth state. Please restart Google sign-in.",
        )

    if record.get("consumed"):
        raise GoogleOAuthError(
            400,
            "state_replayed",
            "This OAuth authorization response was already used. Please try again.",
        )

    expires_at = record.get("expires_at")
    now = _utcnow()
    if isinstance(expires_at, datetime) and _as_naive_utc(expires_at) < now:
        await db.google_oauth_states.update_one(
            {"state_hash": state_hash, "consumed": False},
            {"$set": {"consumed": True, "consumed_at": now}},
        )
        raise GoogleOAuthError(
            400,
            "state_expired",
            "OAuth authorization session expired. Please restart Google sign-in.",
        )

    claim = await db.google_oauth_states.update_one(
        {"state_hash": state_hash, "consumed": False},
        {"$set": {"consumed": True, "consumed_at": now}},
    )
    if claim.modified_count != 1:
        raise GoogleOAuthError(
            400,
            "state_replayed",
            "This OAuth authorization response was already used.",
        )
    return record


async def _exchange_code_for_token(
    *,
    code: str,
    redirect_uri: str,
    client_cls: Any = None,
) -> str:
    settings = get_settings()
    if not settings.has_google_oauth:
        raise GoogleOAuthError(503, "oauth_not_configured", "Google OAuth is not configured.")

    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(
            timeout=15.0,
            headers={"Accept": "application/json"},
        ) as client:
            resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
            )
    except httpx.RequestError as exc:
        raise GoogleOAuthError(
            502,
            "google_unreachable",
            "Could not reach Google to complete OAuth token exchange.",
        ) from exc

    try:
        payload = resp.json()
    except ValueError as exc:
        raise GoogleOAuthError(
            502,
            "google_invalid_response",
            "Google returned an invalid OAuth token response.",
        ) from exc

    if not isinstance(payload, dict):
        raise GoogleOAuthError(502, "google_invalid_response", "Unexpected Google token response.")

    if payload.get("error"):
        err_code = str(payload.get("error"))
        if err_code == "invalid_grant":
            raise GoogleOAuthError(
                400,
                "invalid_code",
                "Google authorization code is invalid or expired. Please try again.",
            )
        if err_code == "redirect_uri_mismatch":
            raise GoogleOAuthError(
                400,
                "redirect_uri_mismatch",
                "Google OAuth callback URL mismatch. Check GOOGLE_OAUTH_REDIRECT_URI configuration.",
            )
        raise GoogleOAuthError(
            400,
            "google_oauth_error",
            str(payload.get("error_description") or "Google authorization failed."),
        )

    if resp.status_code != 200:
        raise GoogleOAuthError(
            502,
            "google_token_exchange_failed",
            f"Google token exchange failed with HTTP {resp.status_code}.",
        )

    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        raise GoogleOAuthError(
            502,
            "missing_access_token",
            "Google did not return an access token.",
        )

    return access_token


async def _fetch_google_user_profile(
    *,
    access_token: str,
    client_cls: Any = None,
) -> dict[str, Any]:
    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(
            timeout=15.0,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {access_token}",
            },
        ) as client:
            resp = await client.get(GOOGLE_USERINFO_URL)
    except httpx.RequestError as exc:
        raise GoogleOAuthError(502, "google_unreachable", "Could not reach Google userinfo API.") from exc

    if resp.status_code == 401:
        raise GoogleOAuthError(
            401,
            "google_token_invalid",
            "Google access token was rejected or expired. Please try signing in again.",
        )
    if resp.status_code >= 400:
        raise GoogleOAuthError(
            502,
            "google_api_error",
            f"Google userinfo API returned HTTP {resp.status_code}.",
        )

    try:
        user_data = resp.json()
    except ValueError as exc:
        raise GoogleOAuthError(
            502,
            "google_invalid_response",
            "Invalid JSON returned from Google userinfo API.",
        ) from exc

    if not isinstance(user_data, dict) or not user_data.get("sub") or not user_data.get("email"):
        raise GoogleOAuthError(
            502,
            "google_invalid_response",
            "Google user profile was incomplete.",
        )

    return {
        "google_id": str(user_data["sub"]),
        "email": str(user_data["email"]).strip().lower(),
        "email_verified": bool(user_data.get("email_verified")),
        "name": str(user_data.get("name") or "").strip(),
        "picture": str(user_data.get("picture") or "").strip(),
    }


async def _allocate_unique_username(db: Any, email: str, name: str) -> str:
    seed = (email.split("@", 1)[0] if email else "") or name or "google_user"
    base = re.sub(r"[^a-zA-Z0-9_]", "_", seed.lower()).strip("_")
    if len(base) < 3:
        base = f"g_{base or 'user'}"
    base = base[:24]

    candidate = base
    suffix = 0
    while await db.users.find_one({"username": candidate}):
        suffix += 1
        candidate = f"{base[:24]}_{suffix}"[:32]
    return candidate


async def complete_google_login_callback(
    body: GoogleOAuthCallbackRequest,
    *,
    client_cls: Any = None,
) -> GoogleLoginTokenResponse:
    state_record = await _consume_oauth_state(body.state)
    if body.error:
        msg = (
            "Google sign-in was cancelled."
            if body.error == "access_denied"
            else (body.error_description or "Google sign-in was denied.")
        )
        raise GoogleOAuthError(400, "oauth_denied", msg)
    if not body.code:
        raise GoogleOAuthError(400, "missing_code", "Missing Google authorization code.")

    access_token = await _exchange_code_for_token(
        code=body.code,
        redirect_uri=state_record["redirect_uri"],
        client_cls=client_cls,
    )
    g_user = await _fetch_google_user_profile(
        access_token=access_token,
        client_cls=client_cls,
    )

    if not g_user["email_verified"]:
        raise GoogleOAuthError(
            400,
            "email_not_verified",
            "Your Google account email must be verified to sign in.",
        )

    db = get_db()
    settings = get_settings()
    now = _utcnow()
    is_new_user = False

    user = await db.users.find_one({"google_id": g_user["google_id"]})
    if not user:
        existing_by_email = await db.users.find_one({"email": g_user["email"]})
        if existing_by_email:
            await db.users.update_one(
                {"_id": existing_by_email["_id"]},
                {
                    "$set": {
                        "google_id": g_user["google_id"],
                        "google_email": g_user["email"],
                        "updated_at": now,
                    }
                },
            )
            user = await db.users.find_one({"_id": existing_by_email["_id"]})

    if not user:
        is_new_user = True
        username = await _allocate_unique_username(db, g_user["email"], g_user["name"])
        ins = await db.users.insert_one(
            {
                "username": username,
                "email": g_user["email"],
                "password_hash": None,
                "auth_provider": "google",
                "google_id": g_user["google_id"],
                "google_email": g_user["email"],
                "created_at": now,
                "updated_at": now,
            }
        )
        user_id = str(ins.inserted_id)
        profile_doc = UserProfile(
            user_id=user_id,
            full_name=g_user["name"],
            email=g_user["email"],
        ).model_dump()
        await db.profiles.insert_one(profile_doc)
    else:
        user_id = str(user["_id"])
        username = user["username"]
        profile = await db.profiles.find_one({"user_id": user_id})
        if not profile:
            await db.profiles.insert_one(
                UserProfile(
                    user_id=user_id,
                    full_name=g_user["name"],
                    email=user.get("email") or g_user["email"],
                ).model_dump()
            )
        else:
            updates: dict[str, Any] = {}
            if not profile.get("full_name") and g_user["name"]:
                updates["full_name"] = g_user["name"]
            if not profile.get("email") and g_user["email"]:
                updates["email"] = g_user["email"]
            if updates:
                updates["updated_at"] = now
                await db.profiles.update_one({"user_id": user_id}, {"$set": updates})

    return GoogleLoginTokenResponse(
        access_token=create_access_token(user_id, username),
        refresh_token=create_refresh_token(user_id),
        expires_in=settings.jwt_expire_minutes * 60,
        is_new_user=is_new_user,
        google_email=g_user["email"],
        name=g_user["name"],
        next_path=state_record.get("next_path") or "/dashboard",
    )
