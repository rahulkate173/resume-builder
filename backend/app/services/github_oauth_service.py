"""
backend/app/services/github_oauth_service.py
Secure GitHub OAuth2 login, explicit private-repository authorization,
Fernet-style authenticated encrypted token storage, ephemeral repo context
extraction, and clean disconnect/revocation handling.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets as py_secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlencode, urlparse

import httpx

from app.core.config import get_settings
from app.core.database import get_db
from app.core.secret_crypto import (
    decrypt_secret,
    encrypt_secret,
    fingerprint_api_key,
    mask_api_key,
)
from app.core.security import create_access_token, create_refresh_token
from app.models.github_oauth import (
    GitHubAuthorizedRepoItem,
    GitHubAuthorizedReposResponse,
    GitHubDisconnectResponse,
    GitHubLoginTokenResponse,
    GitHubOAuthCallbackRequest,
    GitHubOAuthIntent,
    GitHubOAuthStartResponse,
    GitHubOAuthStatusResponse,
    GitHubRepoContextResponse,
    SelectedGitHubRepo,
)
from app.models.profile import UserProfile

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"
GITHUB_REVOCATION_URL = "https://github.com/settings/applications"

_SAFE_NEXT_PREFIXES = (
    "/dashboard",
    "/profile",
    "/jd-resume",
    "/upload-resume",
    "/secrets",
    "/editor",
)

_CREDENTIAL_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{10,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(?:bearer|token|secret|password|api_key)\s*[:=]\s*['\"]?[A-Za-z0-9._~+/-]{12,}['\"]?"),
)


class GitHubOAuthError(Exception):
    """Structured error surfaced cleanly to routers and the JD pipeline."""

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


def sanitize_repo_context_text(text: str, *, max_chars: int = 1200) -> str:
    """
    Strip HTML/markdown image noise and redact any credential-like substrings
    so secrets inside private repos never reach LLM prompts, logs, or resumes.
    """
    if not text:
        return ""
    cleaned = str(text)
    for pattern in _CREDENTIAL_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"[`*_#>]+", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_chars].strip()


def _parse_scopes(scope_header_or_value: str | list[str] | None) -> list[str]:
    if not scope_header_or_value:
        return []
    if isinstance(scope_header_or_value, list):
        raw_items = scope_header_or_value
    else:
        raw_items = re.split(r"[\s,]+", str(scope_header_or_value))
    seen: list[str] = []
    for item in raw_items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _has_private_repo_scope(scopes: list[str], *, from_oauth_exchange: bool = False) -> bool:
    """
    Classic OAuth tokens list granted scopes (e.g. 'repo', 'public_repo').
    Fine-grained GitHub App user tokens return an empty scope string.
    """
    if not scopes:
        return from_oauth_exchange
    return "repo" in scopes


def _validate_redirect_uri(redirect_uri: Optional[str]) -> str:
    settings = get_settings()
    configured = (settings.github_oauth_redirect_uri or "").strip()
    if configured:
        if redirect_uri and redirect_uri.strip() != configured:
            raise GitHubOAuthError(
                400,
                "invalid_redirect_uri",
                "Redirect URI does not match the configured GitHub OAuth callback URL.",
            )
        return configured

    candidate = (redirect_uri or "").strip()
    if not candidate:
        default_origin = (
            settings.allowed_origins[0]
            if settings.allowed_origins
            else "http://localhost:5173"
        )
        return f"{default_origin.rstrip('/')}/auth/github/callback"

    parsed = urlparse(candidate)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.fragment
        or parsed.path != "/auth/github/callback"
    ):
        raise GitHubOAuthError(
            400,
            "invalid_redirect_uri",
            "Invalid GitHub OAuth redirect URI.",
        )

    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    allowed = {o.rstrip("/") for o in settings.allowed_origins}
    if origin not in allowed:
        raise GitHubOAuthError(
            400,
            "invalid_redirect_uri",
            "Redirect URI origin is not in ALLOWED_ORIGINS.",
        )
    return candidate


def _sanitize_next_path(next_path: Optional[str], intent: GitHubOAuthIntent) -> str:
    default_path = "/profile" if intent == "connect_repos" else "/dashboard"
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


def _scope_explanation(intent: GitHubOAuthIntent, scopes: list[str]) -> str:
    if intent == "login":
        return (
            "Sign in uses the minimum read-only scopes (read:user, user:email) to verify your "
            "GitHub identity and email. It does not request access to any private repositories."
        )
    scope_str = ", ".join(scopes) if scopes else "fine-grained repository permissions"
    return (
        f"Requests GitHub OAuth scope ({scope_str}) — the minimum OAuth permission needed to "
        "list and read private repositories you explicitly choose for resume context. "
        "Connecting does not import or analyze every repository by default."
    )


async def start_github_oauth(
    *,
    intent: GitHubOAuthIntent,
    user_id: Optional[str] = None,
    redirect_uri: Optional[str] = None,
    next_path: Optional[str] = None,
) -> GitHubOAuthStartResponse:
    settings = get_settings()
    if not settings.has_github_oauth:
        raise GitHubOAuthError(
            503,
            "oauth_not_configured",
            "GitHub OAuth is not configured on the server (set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET).",
        )
    if intent == "connect_repos" and not user_id:
        raise GitHubOAuthError(
            401,
            "authentication_required",
            "You must be signed in to connect GitHub repositories.",
        )

    validated_redirect = _validate_redirect_uri(redirect_uri)
    safe_next = _sanitize_next_path(next_path, intent)
    raw_scope = (
        settings.github_oauth_login_scope
        if intent == "login"
        else settings.github_oauth_repo_scope
    )
    requested_scopes = _parse_scopes(raw_scope)

    state = py_secrets.token_urlsafe(32)
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = _utcnow()
    expires_at = now + timedelta(seconds=max(60, settings.github_oauth_state_ttl_seconds))

    db = get_db()
    await db.github_oauth_states.insert_one(
        {
            "state_hash": state_hash,
            "intent": intent,
            "user_id": user_id if intent == "connect_repos" else None,
            "redirect_uri": validated_redirect,
            "next_path": safe_next,
            "requested_scopes": requested_scopes,
            "consumed": False,
            "created_at": now,
            "expires_at": expires_at,
        }
    )

    params: dict[str, str] = {
        "client_id": settings.github_client_id or "",
        "redirect_uri": validated_redirect,
        "state": state,
    }
    if requested_scopes:
        params["scope"] = " ".join(requested_scopes)

    return GitHubOAuthStartResponse(
        authorize_url=f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}",
        state=state,
        intent=intent,
        requested_scopes=requested_scopes,
        scope_explanation=_scope_explanation(intent, requested_scopes),
    )


async def _consume_oauth_state(
    *,
    state: str,
    expected_intent: GitHubOAuthIntent,
    current_user_id: Optional[str] = None,
) -> dict[str, Any]:
    if not state or len(state.strip()) < 8:
        raise GitHubOAuthError(400, "invalid_state", "Missing or invalid OAuth state.")

    db = get_db()
    state_hash = hashlib.sha256(state.strip().encode("utf-8")).hexdigest()
    record = await db.github_oauth_states.find_one({"state_hash": state_hash})
    if not record:
        raise GitHubOAuthError(
            400,
            "invalid_state",
            "Invalid or expired OAuth state. Please restart GitHub authorization.",
        )

    if record.get("consumed"):
        raise GitHubOAuthError(
            400,
            "state_replayed",
            "This OAuth authorization response was already used. Please try again.",
        )

    expires_at = record.get("expires_at")
    now = _utcnow()
    if isinstance(expires_at, datetime) and _as_naive_utc(expires_at) < now:
        await db.github_oauth_states.update_one(
            {"state_hash": state_hash, "consumed": False},
            {"$set": {"consumed": True, "consumed_at": now}},
        )
        raise GitHubOAuthError(
            400,
            "state_expired",
            "OAuth authorization session expired. Please restart GitHub authorization.",
        )

    if record.get("intent") != expected_intent:
        raise GitHubOAuthError(
            400,
            "intent_mismatch",
            "OAuth state does not match the requested authorization flow.",
        )

    if expected_intent == "connect_repos":
        bound_user = record.get("user_id")
        if not current_user_id or bound_user != current_user_id:
            await db.github_oauth_states.update_one(
                {"state_hash": state_hash, "consumed": False},
                {"$set": {"consumed": True, "consumed_at": now}},
            )
            raise GitHubOAuthError(
                403,
                "oauth_user_mismatch",
                "This GitHub OAuth session belongs to a different user.",
            )

    claim = await db.github_oauth_states.update_one(
        {"state_hash": state_hash, "consumed": False},
        {"$set": {"consumed": True, "consumed_at": now}},
    )
    if claim.modified_count != 1:
        raise GitHubOAuthError(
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
) -> tuple[str, list[str]]:
    settings = get_settings()
    if not settings.has_github_oauth:
        raise GitHubOAuthError(503, "oauth_not_configured", "GitHub OAuth is not configured.")

    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(
            timeout=15.0,
            headers={"Accept": "application/json"},
        ) as client:
            resp = await client.post(
                GITHUB_ACCESS_TOKEN_URL,
                data={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
    except httpx.RequestError as exc:
        raise GitHubOAuthError(
            502,
            "github_unreachable",
            "Could not reach GitHub to complete OAuth token exchange.",
        ) from exc

    if resp.status_code != 200:
        raise GitHubOAuthError(
            502,
            "github_token_exchange_failed",
            f"GitHub token exchange failed with HTTP {resp.status_code}.",
        )

    try:
        payload = resp.json()
    except ValueError as exc:
        raise GitHubOAuthError(
            502,
            "github_invalid_response",
            "GitHub returned an invalid OAuth token response.",
        ) from exc

    if not isinstance(payload, dict):
        raise GitHubOAuthError(502, "github_invalid_response", "Unexpected GitHub token response.")

    if payload.get("error"):
        err_code = str(payload.get("error"))
        if err_code == "bad_verification_code":
            raise GitHubOAuthError(
                400,
                "invalid_code",
                "GitHub authorization code is invalid or expired. Please try again.",
            )
        if err_code == "redirect_uri_mismatch":
            raise GitHubOAuthError(
                400,
                "redirect_uri_mismatch",
                "GitHub OAuth callback URL mismatch. Check GITHUB_OAUTH_REDIRECT_URI configuration.",
            )
        raise GitHubOAuthError(
            400,
            "github_oauth_error",
            str(payload.get("error_description") or "GitHub authorization failed."),
        )

    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        raise GitHubOAuthError(
            502,
            "missing_access_token",
            "GitHub did not return an access token.",
        )

    scopes = _parse_scopes(payload.get("scope"))
    return access_token, scopes


def _raise_for_github_api_error(
    resp: httpx.Response,
    *,
    context_label: str = "GitHub",
    repo_full_name: Optional[str] = None,
) -> None:
    if resp.status_code == 401:
        raise GitHubOAuthError(
            401,
            "github_token_revoked",
            "GitHub authorization was revoked or expired. Reconnect GitHub to continue.",
        )
    if resp.status_code == 429 or (
        resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0"
    ):
        reset_raw = resp.headers.get("X-RateLimit-Reset")
        reset_note = ""
        if reset_raw and str(reset_raw).isdigit():
            reset_dt = datetime.fromtimestamp(int(reset_raw), tz=timezone.utc)
            reset_note = f" Resets around {reset_dt.strftime('%H:%M UTC')}."
        raise GitHubOAuthError(
            429,
            "github_rate_limited",
            f"GitHub API rate limit reached.{reset_note}".strip(),
        )
    if resp.status_code == 403:
        if repo_full_name:
            raise GitHubOAuthError(
                403,
                "github_repo_inaccessible",
                f"Access denied to '{repo_full_name}'. Check repository permissions or organization SSO authorization.",
            )
        raise GitHubOAuthError(
            403,
            "github_missing_permissions",
            "Missing required GitHub permissions. Re-authorize Resume Builder with repository access.",
        )
    if resp.status_code == 404 and repo_full_name:
        raise GitHubOAuthError(
            404,
            "github_repo_inaccessible",
            f"Repository '{repo_full_name}' was not found or is no longer accessible.",
        )
    if resp.status_code >= 400:
        raise GitHubOAuthError(
            502,
            "github_api_error",
            f"{context_label} returned HTTP {resp.status_code}.",
        )


async def _fetch_github_user_profile(
    *,
    access_token: str,
    include_emails: bool = False,
    client_cls: Any = None,
) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {access_token}",
    }
    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(timeout=15.0, headers=headers) as client:
            user_resp = await client.get(f"{GITHUB_API_BASE}/user")
            _raise_for_github_api_error(user_resp, context_label="GitHub user lookup")
            user_data = user_resp.json()

            verified_email: Optional[str] = None
            if include_emails:
                emails_resp = await client.get(f"{GITHUB_API_BASE}/user/emails")
                if emails_resp.status_code == 200:
                    emails_json = emails_resp.json()
                    if isinstance(emails_json, list):
                        primary_verified = next(
                            (
                                item.get("email")
                                for item in emails_json
                                if isinstance(item, dict)
                                and item.get("primary")
                                and item.get("verified")
                                and item.get("email")
                            ),
                            None,
                        )
                        any_verified = next(
                            (
                                item.get("email")
                                for item in emails_json
                                if isinstance(item, dict)
                                and item.get("verified")
                                and item.get("email")
                            ),
                            None,
                        )
                        verified_email = primary_verified or any_verified
    except GitHubOAuthError:
        raise
    except httpx.RequestError as exc:
        raise GitHubOAuthError(502, "github_unreachable", "Could not reach GitHub API.") from exc
    except ValueError as exc:
        raise GitHubOAuthError(502, "github_invalid_response", "Invalid JSON returned from GitHub.") from exc

    if not isinstance(user_data, dict) or not user_data.get("id") or not user_data.get("login"):
        raise GitHubOAuthError(502, "github_invalid_response", "GitHub user profile was incomplete.")

    return {
        "github_id": str(user_data["id"]),
        "login": str(user_data["login"]),
        "name": str(user_data.get("name") or ""),
        "avatar_url": str(user_data.get("avatar_url") or ""),
        "html_url": str(user_data.get("html_url") or f"https://github.com/{user_data['login']}"),
        "verified_email": (verified_email or "").strip().lower() or None,
    }


async def _allocate_unique_username(db: Any, github_login: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9_]", "_", (github_login or "github_user").lower()).strip("_")
    if len(base) < 3:
        base = f"gh_{base or 'user'}"
    base = base[:24]

    candidate = base
    suffix = 0
    while await db.users.find_one({"username": candidate}):
        suffix += 1
        candidate = f"{base[:24]}_{suffix}"[:32]
    return candidate


async def complete_github_login_callback(
    body: GitHubOAuthCallbackRequest,
    *,
    client_cls: Any = None,
) -> GitHubLoginTokenResponse:
    state_record = await _consume_oauth_state(
        state=body.state,
        expected_intent="login",
    )
    if body.error:
        msg = (
            "GitHub sign-in was cancelled."
            if body.error == "access_denied"
            else (body.error_description or "GitHub sign-in was denied.")
        )
        raise GitHubOAuthError(400, "oauth_denied", msg)
    if not body.code:
        raise GitHubOAuthError(400, "missing_code", "Missing GitHub authorization code.")

    access_token, _ = await _exchange_code_for_token(
        code=body.code,
        redirect_uri=state_record["redirect_uri"],
        client_cls=client_cls,
    )
    gh_user = await _fetch_github_user_profile(
        access_token=access_token,
        include_emails=True,
        client_cls=client_cls,
    )

    db = get_db()
    settings = get_settings()
    now = _utcnow()
    is_new_user = False

    user = await db.users.find_one({"github_id": gh_user["github_id"]})
    if not user and gh_user["verified_email"]:
        existing_by_email = await db.users.find_one({"email": gh_user["verified_email"]})
        if existing_by_email:
            await db.users.update_one(
                {"_id": existing_by_email["_id"]},
                {
                    "$set": {
                        "github_id": gh_user["github_id"],
                        "github_login": gh_user["login"],
                        "updated_at": now,
                    }
                },
            )
            user = await db.users.find_one({"_id": existing_by_email["_id"]})

    if not user:
        is_new_user = True
        username = await _allocate_unique_username(db, gh_user["login"])
        email = gh_user["verified_email"] or f"{gh_user['github_id']}+{username}@users.noreply.github.com"
        ins = await db.users.insert_one(
            {
                "username": username,
                "email": email,
                "password_hash": None,
                "auth_provider": "github",
                "github_id": gh_user["github_id"],
                "github_login": gh_user["login"],
                "created_at": now,
                "updated_at": now,
            }
        )
        user_id = str(ins.inserted_id)
        profile_doc = UserProfile(
            user_id=user_id,
            full_name=gh_user["name"],
            email=email if not email.endswith("@users.noreply.github.com") else "",
            github=gh_user["html_url"],
            github_username=gh_user["login"],
        ).model_dump()
        await db.profiles.insert_one(profile_doc)
    else:
        user_id = str(user["_id"])
        username = user["username"]
        # Ensure a profile exists and gently fill missing GitHub username if blank
        profile = await db.profiles.find_one({"user_id": user_id})
        if not profile:
            await db.profiles.insert_one(
                UserProfile(
                    user_id=user_id,
                    full_name=gh_user["name"],
                    email=user.get("email", ""),
                    github=gh_user["html_url"],
                    github_username=gh_user["login"],
                ).model_dump()
            )
        elif not profile.get("github_username"):
            await db.profiles.update_one(
                {"user_id": user_id},
                {
                    "$set": {
                        "github_username": gh_user["login"],
                        "github": profile.get("github") or gh_user["html_url"],
                        "updated_at": now,
                    }
                },
            )

    return GitHubLoginTokenResponse(
        access_token=create_access_token(user_id, username),
        refresh_token=create_refresh_token(user_id),
        expires_in=settings.jwt_expire_minutes * 60,
        is_new_user=is_new_user,
        github_login=gh_user["login"],
        next_path=state_record.get("next_path") or "/dashboard",
    )


def _selected_repos_from_doc(doc: Optional[dict[str, Any]]) -> list[SelectedGitHubRepo]:
    raw = (doc or {}).get("github_oauth_selected_repos") or []
    items: list[SelectedGitHubRepo] = []
    for entry in raw:
        if isinstance(entry, dict) and entry.get("full_name"):
            try:
                items.append(SelectedGitHubRepo(**entry))
            except Exception:
                continue
    return items


def _status_response_from_doc(doc: Optional[dict[str, Any]]) -> GitHubOAuthStatusResponse:
    settings = get_settings()
    if not doc:
        return GitHubOAuthStatusResponse(oauth_configured=settings.has_github_oauth)

    raw_status = doc.get("github_oauth_status") or "not_configured"
    has_token = bool(doc.get("github_oauth_encrypted_token"))
    if raw_status not in ("not_configured", "active", "revoked", "insufficient_scope"):
        raw_status = "active" if has_token else "not_configured"
    if raw_status == "active" and not has_token:
        raw_status = "not_configured"

    scopes = list(doc.get("github_oauth_scopes") or [])
    has_private = raw_status == "active" and _has_private_repo_scope(scopes, from_oauth_exchange=True)

    return GitHubOAuthStatusResponse(
        oauth_configured=settings.has_github_oauth,
        connected=raw_status == "active" and has_token,
        status=raw_status,
        status_reason=doc.get("github_oauth_status_reason"),
        github_login=doc.get("github_oauth_login") or "",
        avatar_url=doc.get("github_oauth_avatar_url") or "",
        masked_token=doc.get("github_oauth_masked_token") or "",
        token_fingerprint=doc.get("github_oauth_token_fingerprint") or "",
        granted_scopes=scopes,
        has_private_repo_access=has_private,
        selected_repos=_selected_repos_from_doc(doc),
        connected_at=doc.get("github_oauth_connected_at"),
        updated_at=doc.get("github_oauth_updated_at"),
    )


async def get_github_oauth_status(user_id: str) -> GitHubOAuthStatusResponse:
    db = get_db()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    return _status_response_from_doc(doc)


async def complete_github_connect_callback(
    user_id: str,
    body: GitHubOAuthCallbackRequest,
    *,
    client_cls: Any = None,
) -> GitHubOAuthStatusResponse:
    state_record = await _consume_oauth_state(
        state=body.state,
        expected_intent="connect_repos",
        current_user_id=user_id,
    )
    if body.error:
        msg = (
            "GitHub repository authorization was cancelled."
            if body.error == "access_denied"
            else (body.error_description or "GitHub repository authorization was denied.")
        )
        raise GitHubOAuthError(400, "oauth_denied", msg)
    if not body.code:
        raise GitHubOAuthError(400, "missing_code", "Missing GitHub authorization code.")

    access_token, granted_scopes = await _exchange_code_for_token(
        code=body.code,
        redirect_uri=state_record["redirect_uri"],
        client_cls=client_cls,
    )
    gh_user = await _fetch_github_user_profile(
        access_token=access_token,
        include_emails=False,
        client_cls=client_cls,
    )

    has_private = _has_private_repo_scope(granted_scopes, from_oauth_exchange=True)
    status_val: Literal["active", "insufficient_scope"] = (
        "active" if has_private else "insufficient_scope"
    )
    status_reason = (
        None
        if has_private
        else (
            "GitHub granted read-only or public-only scopes without private repository access ('repo'). "
            "Re-authorize with the 'repo' scope to select private repositories."
        )
    )

    db = get_db()
    now = _utcnow()
    existing_secret = await db.user_secrets.find_one({"user_id": user_id})
    same_github_account = (
        existing_secret
        and existing_secret.get("github_oauth_github_id") == gh_user["github_id"]
    )
    selected_repos = (
        existing_secret.get("github_oauth_selected_repos", [])
        if same_github_account
        else []
    )

    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "user_id": user_id,
                "github_oauth_encrypted_token": encrypt_secret(access_token),
                "github_oauth_masked_token": mask_api_key(access_token),
                "github_oauth_token_fingerprint": fingerprint_api_key(access_token),
                "github_oauth_scopes": granted_scopes,
                "github_oauth_login": gh_user["login"],
                "github_oauth_github_id": gh_user["github_id"],
                "github_oauth_avatar_url": gh_user["avatar_url"],
                "github_oauth_status": status_val,
                "github_oauth_status_reason": status_reason,
                "github_oauth_connected_at": (
                    existing_secret.get("github_oauth_connected_at")
                    if same_github_account and existing_secret.get("github_oauth_connected_at")
                    else now
                ),
                "github_oauth_updated_at": now,
                "github_oauth_selected_repos": selected_repos,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )

    # Convenience: populate profile.github_username if currently blank
    profile = await db.profiles.find_one({"user_id": user_id})
    if profile and not profile.get("github_username"):
        await db.profiles.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "github_username": gh_user["login"],
                    "github": profile.get("github") or gh_user["html_url"],
                    "updated_at": now,
                }
            },
        )

    updated_doc = await db.user_secrets.find_one({"user_id": user_id})
    return _status_response_from_doc(updated_doc)


async def _mark_github_token_status(
    user_id: str,
    *,
    status: Literal["revoked", "insufficient_scope"],
    reason: str,
    clear_token: bool = False,
) -> None:
    db = get_db()
    now = _utcnow()
    updates: dict[str, Any] = {
        "github_oauth_status": status,
        "github_oauth_status_reason": reason,
        "github_oauth_updated_at": now,
        "updated_at": now,
    }
    if clear_token:
        updates["github_oauth_encrypted_token"] = None
    await db.user_secrets.update_one({"user_id": user_id}, {"$set": updates})


async def _get_decrypted_user_github_token(user_id: str) -> tuple[str, dict[str, Any]]:
    db = get_db()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    if not doc or not doc.get("github_oauth_encrypted_token"):
        status = (doc or {}).get("github_oauth_status")
        if status == "revoked":
            raise GitHubOAuthError(
                401,
                "github_token_revoked",
                (doc or {}).get("github_oauth_status_reason")
                or "GitHub authorization was revoked or expired. Reconnect GitHub to access private repositories.",
            )
        raise GitHubOAuthError(
            401,
            "github_not_connected",
            "GitHub is not connected. Authorize GitHub in your Profile to access private repositories.",
        )

    try:
        token = decrypt_secret(doc["github_oauth_encrypted_token"])
    except ValueError as exc:
        raise GitHubOAuthError(
            401,
            "github_token_invalid",
            "Stored GitHub token could not be decrypted. Please reconnect GitHub.",
        ) from exc

    if not token:
        raise GitHubOAuthError(
            401,
            "github_not_connected",
            "GitHub is not connected. Authorize GitHub in your Profile.",
        )
    return token, doc


async def list_authorized_repositories(
    user_id: str,
    *,
    visibility: Literal["all", "public", "private"] = "all",
    client_cls: Any = None,
) -> GitHubAuthorizedReposResponse:
    token, doc = await _get_decrypted_user_github_token(user_id)
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
    }
    effective_client = client_cls or httpx.AsyncClient
    try:
        async with effective_client(timeout=15.0, headers=headers) as client:
            resp = await client.get(
                f"{GITHUB_API_BASE}/user/repos",
                params={
                    "visibility": visibility,
                    "affiliation": "owner,collaborator,organization_member",
                    "sort": "pushed",
                    "per_page": 100,
                },
            )
    except httpx.RequestError as exc:
        raise GitHubOAuthError(502, "github_unreachable", "Could not reach GitHub API.") from exc

    try:
        _raise_for_github_api_error(resp, context_label="GitHub repositories")
    except GitHubOAuthError as exc:
        if exc.code == "github_token_revoked":
            await _mark_github_token_status(
                user_id,
                status="revoked",
                reason=exc.message,
                clear_token=True,
            )
        elif exc.code == "github_missing_permissions":
            await _mark_github_token_status(
                user_id,
                status="insufficient_scope",
                reason=exc.message,
            )
        raise

    try:
        repos_json = resp.json()
    except ValueError as exc:
        raise GitHubOAuthError(
            502,
            "github_invalid_response",
            "GitHub returned an invalid repository payload.",
        ) from exc

    if not isinstance(repos_json, list):
        raise GitHubOAuthError(
            502,
            "github_invalid_response",
            "GitHub returned an unexpected repository list.",
        )

    header_scopes = _parse_scopes(resp.headers.get("X-OAuth-Scopes"))
    effective_scopes = header_scopes or list(doc.get("github_oauth_scopes") or [])
    has_private = _has_private_repo_scope(
        effective_scopes,
        from_oauth_exchange=not bool(header_scopes),
    )
    missing_permissions = bool(header_scopes) and not has_private
    warning = (
        "Your current GitHub authorization lacks the 'repo' scope, so private repositories cannot be listed. "
        "Re-authorize GitHub with private repository access to include them."
        if missing_permissions
        else ""
    )

    selected_set = {
        item.full_name.lower() for item in _selected_repos_from_doc(doc)
    }

    items: list[GitHubAuthorizedRepoItem] = []
    for raw in repos_json:
        if not isinstance(raw, dict):
            continue
        full_name = str(raw.get("full_name") or "").strip()
        name = str(raw.get("name") or "").strip()
        if not full_name and name:
            login = doc.get("github_oauth_login") or ""
            full_name = f"{login}/{name}" if login else name
        items.append(
            GitHubAuthorizedRepoItem(
                id=int(raw.get("id") or 0),
                name=name,
                full_name=full_name,
                description=sanitize_repo_context_text(raw.get("description") or "", max_chars=300),
                url=str(raw.get("html_url") or ""),
                language=str(raw.get("language") or ""),
                topics=[str(t) for t in (raw.get("topics") or []) if isinstance(t, str)],
                stars=int(raw.get("stargazers_count") or 0),
                fork=bool(raw.get("fork", False)),
                private=bool(raw.get("private", False)),
                updated_at=raw.get("pushed_at") or raw.get("updated_at"),
                default_branch=str(raw.get("default_branch") or ""),
                selected=full_name.lower() in selected_set,
            )
        )

    return GitHubAuthorizedReposResponse(
        repositories=items,
        github_login=doc.get("github_oauth_login") or "",
        granted_scopes=effective_scopes,
        has_private_repo_access=has_private,
        missing_permissions=missing_permissions,
        warning=warning,
    )


async def update_selected_repositories(
    user_id: str,
    repositories: list[SelectedGitHubRepo],
) -> GitHubOAuthStatusResponse:
    db = get_db()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    if not doc or not doc.get("github_oauth_encrypted_token"):
        raise GitHubOAuthError(
            401,
            "github_not_connected",
            "Connect GitHub first before selecting private repositories for resume context.",
        )

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for repo in repositories:
        key = repo.full_name.lower()
        if key in seen:
            continue
        seen.add(key)
        # Store identifiers and minimal display metadata only (no private README/code content)
        deduped.append(
            {
                "full_name": repo.full_name,
                "name": repo.name or repo.full_name.split("/")[-1],
                "private": bool(repo.private),
                "url": repo.url or f"https://github.com/{repo.full_name}",
                "description": sanitize_repo_context_text(repo.description, max_chars=240),
                "language": repo.language,
                "topics": list(repo.topics[:8]),
                "stars": int(repo.stars),
            }
        )

    now = _utcnow()
    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "github_oauth_selected_repos": deduped,
                "github_oauth_updated_at": now,
                "updated_at": now,
            }
        },
    )
    updated = await db.user_secrets.find_one({"user_id": user_id})
    return _status_response_from_doc(updated)


async def fetch_ephemeral_repo_context(
    user_id: str,
    full_name: str,
    *,
    client_cls: Any = None,
) -> GitHubRepoContextResponse:
    """
    Fetch ephemeral context (metadata, languages, sanitized README excerpt) for a
    single authorized repository using ONLY `user_id`'s encrypted OAuth token.
    Raw README/repository content is NEVER persisted in MongoDB.
    """
    cleaned_name = full_name.strip()
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", cleaned_name):
        raise GitHubOAuthError(400, "invalid_repository", "Invalid repository full_name.")

    token, _doc = await _get_decrypted_user_github_token(user_id)
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
    }
    effective_client = client_cls or httpx.AsyncClient

    try:
        async with effective_client(timeout=15.0, headers=headers) as client:
            repo_resp = await client.get(f"{GITHUB_API_BASE}/repos/{cleaned_name}")
            try:
                _raise_for_github_api_error(
                    repo_resp,
                    context_label="GitHub repository",
                    repo_full_name=cleaned_name,
                )
            except GitHubOAuthError as exc:
                if exc.code == "github_token_revoked":
                    await _mark_github_token_status(
                        user_id,
                        status="revoked",
                        reason=exc.message,
                        clear_token=True,
                    )
                raise

            repo_data = repo_resp.json()
            if not isinstance(repo_data, dict):
                raise GitHubOAuthError(502, "github_invalid_response", "Invalid repository payload.")

            languages: list[str] = []
            lang_resp = await client.get(f"{GITHUB_API_BASE}/repos/{cleaned_name}/languages")
            if lang_resp.status_code == 200:
                lang_json = lang_resp.json()
                if isinstance(lang_json, dict):
                    languages = [str(k) for k in list(lang_json.keys())[:6]]

            readme_excerpt = ""
            readme_resp = await client.get(f"{GITHUB_API_BASE}/repos/{cleaned_name}/readme")
            if readme_resp.status_code == 200:
                readme_json = readme_resp.json()
                if isinstance(readme_json, dict) and readme_json.get("content"):
                    try:
                        decoded = base64.b64decode(
                            str(readme_json["content"]), validate=False
                        ).decode("utf-8", errors="ignore")
                        readme_excerpt = sanitize_repo_context_text(decoded, max_chars=900)
                    except Exception:
                        readme_excerpt = ""
    except GitHubOAuthError:
        raise
    except httpx.RequestError as exc:
        raise GitHubOAuthError(502, "github_unreachable", "Could not reach GitHub API.") from exc
    except ValueError as exc:
        raise GitHubOAuthError(502, "github_invalid_response", "GitHub returned invalid JSON.") from exc

    description = sanitize_repo_context_text(repo_data.get("description") or "", max_chars=300)
    primary_lang = str(repo_data.get("language") or (languages[0] if languages else ""))
    topics = [str(t) for t in (repo_data.get("topics") or []) if isinstance(t, str)]

    summary_parts = [p for p in (description, readme_excerpt) if p]
    context_summary = " — ".join(summary_parts)[:1000]

    return GitHubRepoContextResponse(
        full_name=str(repo_data.get("full_name") or cleaned_name),
        name=str(repo_data.get("name") or cleaned_name.split("/")[-1]),
        private=bool(repo_data.get("private", False)),
        url=str(repo_data.get("html_url") or f"https://github.com/{cleaned_name}"),
        description=description,
        language=primary_lang,
        languages=languages or ([primary_lang] if primary_lang else []),
        topics=topics,
        stars=int(repo_data.get("stargazers_count") or 0),
        context_summary=context_summary,
        retained_in_db=False,
    )


async def get_selected_authorized_repos_for_jd(
    user_id: Optional[str],
    *,
    summary: str = "",
    limit: int = 10,
    client_cls: Any = None,
) -> tuple[list[dict[str, Any]], str, str]:
    """
    Resolve explicitly selected authorized repositories (including private repos)
    for `user_id` during JD HITL preparation.
    Does NOT fetch all private repos by default — only those the user selected.
    Returns (repo_dicts, oauth_status, warning_message).
    """
    if not user_id:
        return [], "not_configured", ""

    db = get_db()
    doc = await db.user_secrets.find_one({"user_id": user_id})
    status_info = _status_response_from_doc(doc)
    selected = status_info.selected_repos

    if status_info.status == "revoked":
        return [], "revoked", (
            status_info.status_reason
            or "GitHub authorization was revoked. Public repositories still work; reconnect GitHub for private repos."
        )
    if status_info.status == "insufficient_scope":
        return [], "insufficient_scope", (
            status_info.status_reason
            or "GitHub connection lacks 'repo' scope for private repositories."
        )
    if not status_info.connected or not selected:
        return [], status_info.status, ""

    summary_words = set(re.findall(r"\w+", (summary or "").lower()))
    resolved: list[dict[str, Any]] = []
    warnings: list[str] = []

    for repo_ref in selected[:limit]:
        try:
            ctx = await fetch_ephemeral_repo_context(
                user_id,
                repo_ref.full_name,
                client_cls=client_cls,
            )
            text_words = set(
                re.findall(
                    r"\w+",
                    f"{ctx.name} {ctx.context_summary} {ctx.language} {' '.join(ctx.topics)}".lower(),
                )
            )
            overlap = len(summary_words & text_words) if summary_words else 0
            resolved.append(
                {
                    "name": ctx.name,
                    "full_name": ctx.full_name,
                    "description": ctx.description or ctx.context_summary[:240],
                    "context_summary": ctx.context_summary,
                    "language": ctx.language,
                    "languages": ctx.languages,
                    "topics": ctx.topics,
                    "stars": ctx.stars,
                    "url": ctx.url,
                    "private": ctx.private,
                    "authorized": True,
                    "relevance_score": overlap,
                }
            )
        except GitHubOAuthError as exc:
            warnings.append(exc.message)
            if exc.code in ("github_token_revoked", "github_rate_limited"):
                return resolved, (
                    "revoked" if exc.code == "github_token_revoked" else "rate_limited"
                ), exc.message

    return resolved, "active", "; ".join(warnings)


async def enrich_selected_github_repos_for_generation(
    user_id: str,
    selected_repos: list[dict[str, Any]],
    *,
    client_cls: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    For any explicitly selected private (or full_name-identified) repo passed into
    JD resume generation, verify ownership/authorization via `user_id`'s OAuth token
    and attach sanitized ephemeral context. Never uses another user's token.
    """
    enriched: list[dict[str, Any]] = []
    warnings: list[str] = []

    for repo in selected_repos:
        if not isinstance(repo, dict):
            continue
        is_private = bool(repo.get("private"))
        full_name = str(repo.get("full_name") or "").strip()
        if not is_private:
            enriched.append(repo)
            continue

        if not full_name:
            raise GitHubOAuthError(
                400,
                "invalid_repository",
                "Selected private repository is missing full_name.",
            )

        ctx = await fetch_ephemeral_repo_context(
            user_id,
            full_name,
            client_cls=client_cls,
        )
        enriched.append(
            {
                **repo,
                "name": ctx.name,
                "full_name": ctx.full_name,
                "description": ctx.description or sanitize_repo_context_text(repo.get("description") or "", max_chars=240),
                "context_summary": ctx.context_summary,
                "language": ctx.language or repo.get("language", ""),
                "languages": ctx.languages,
                "topics": ctx.topics or repo.get("topics") or [],
                "stars": ctx.stars,
                "url": ctx.url,
                "private": True,
            }
        )

    return enriched, warnings


async def disconnect_github_oauth(
    user_id: str,
    *,
    client_cls: Any = None,
) -> GitHubDisconnectResponse:
    db = get_db()
    settings = get_settings()
    doc = await db.user_secrets.find_one({"user_id": user_id})

    revoked_remotely = False
    encrypted_token = (doc or {}).get("github_oauth_encrypted_token")
    if encrypted_token and settings.has_github_oauth:
        try:
            raw_token = decrypt_secret(encrypted_token)
        except ValueError:
            raw_token = ""
        if raw_token:
            effective_client = client_cls or httpx.AsyncClient
            try:
                async with effective_client(timeout=5.0) as client:
                    resp = await client.request(
                        "DELETE",
                        f"{GITHUB_API_BASE}/applications/{settings.github_client_id}/token",
                        auth=(settings.github_client_id or "", settings.github_client_secret or ""),
                        headers={"Accept": "application/vnd.github+json"},
                        json={"access_token": raw_token},
                    )
                    if resp.status_code in (204, 200, 404):
                        revoked_remotely = True
            except Exception:
                revoked_remotely = False

    now = _utcnow()
    await db.user_secrets.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "github_oauth_encrypted_token": None,
                "github_oauth_masked_token": "",
                "github_oauth_token_fingerprint": "",
                "github_oauth_scopes": [],
                "github_oauth_login": "",
                "github_oauth_github_id": "",
                "github_oauth_avatar_url": "",
                "github_oauth_status": "not_configured",
                "github_oauth_status_reason": None,
                "github_oauth_selected_repos": [],
                "github_oauth_connected_at": None,
                "github_oauth_updated_at": now,
                "updated_at": now,
            }
        },
    )

    # Clear cached GitHub repo briefs/sync state from profile and Supermemory
    try:
        await db.profiles.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "github_sync_state": {},
                    "github_synced_repos": [],
                    "updated_at": now,
                }
            },
        )
    except Exception:
        pass

    try:
        from app.services.supermemory_service import delete_user_repo_memories

        await delete_user_repo_memories(user_id)
    except Exception:
        pass

    msg = (
        "GitHub disconnected, encrypted token removed, and selected private repository list cleared."
        if revoked_remotely
        else (
            "GitHub disconnected locally and encrypted token removed. "
            "To also revoke the grant on GitHub, remove Resume Builder in your GitHub Authorized OAuth Apps settings."
        )
    )
    return GitHubDisconnectResponse(
        disconnected=True,
        github_revoked_remotely=revoked_remotely,
        message=msg,
        revocation_url=GITHUB_REVOCATION_URL,
    )
