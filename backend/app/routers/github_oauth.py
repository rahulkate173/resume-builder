"""
backend/app/routers/github_oauth.py
GitHub OAuth endpoints for:
1) Sign-in with GitHub (minimum identity scopes: read:user, user:email)
2) Explicit private-repository authorization in Profile / JD Resume (scope: repo)
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from app.core.config import get_settings
from app.core.security import get_current_user
from app.models.github_oauth import (
    GitHubAuthorizedReposResponse,
    GitHubDisconnectResponse,
    GitHubLoginTokenResponse,
    GitHubOAuthCallbackRequest,
    GitHubOAuthStartRequest,
    GitHubOAuthStartResponse,
    GitHubOAuthStatusResponse,
    GitHubRepoContextRequest,
    GitHubRepoContextResponse,
    GitHubSelectReposRequest,
)
from app.services.github_oauth_service import (
    GitHubOAuthError,
    complete_github_connect_callback,
    complete_github_login_callback,
    disconnect_github_oauth,
    fetch_ephemeral_repo_context,
    get_github_oauth_status,
    list_authorized_repositories,
    start_github_oauth,
    update_selected_repositories,
)
from app.services.github_sync_service import run_background_github_sync

auth_github_router = APIRouter(prefix="/api/v1/auth/github", tags=["auth"])
github_oauth_router = APIRouter(prefix="/api/v1/github/oauth", tags=["github-oauth"])


def _to_http_exception(exc: GitHubOAuthError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


# ── Sign in with GitHub ───────────────────────────────────────────────────────

@auth_github_router.get("/config")
async def get_github_oauth_config():
    """Public capability metadata for GitHub OAuth sign-in & repository access."""
    settings = get_settings()
    login_scopes = [s for s in settings.github_oauth_login_scope.split() if s]
    repo_scopes = [s for s in settings.github_oauth_repo_scope.split() if s]
    return {
        "enabled": settings.has_github_oauth,
        "login_scopes": login_scopes,
        "repo_scopes": repo_scopes,
        "login_explanation": (
            "Uses read-only identity scopes (read:user, user:email) with no access to your repositories."
        ),
        "repo_explanation": (
            "Uses the minimum OAuth repository scope (repo) to list and read private repositories "
            "you explicitly select for resume context."
        ),
    }


@auth_github_router.post("/start", response_model=GitHubOAuthStartResponse)
async def start_github_login(body: GitHubOAuthStartRequest | None = None):
    """Initiate GitHub OAuth sign-in flow with CSRF-protected single-use state."""
    req = body or GitHubOAuthStartRequest()
    try:
        return await start_github_oauth(
            intent="login",
            redirect_uri=req.redirect_uri,
            next_path=req.next_path,
        )
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@auth_github_router.post("/callback", response_model=GitHubLoginTokenResponse)
async def complete_github_login(body: GitHubOAuthCallbackRequest):
    """Exchange GitHub OAuth callback code for Resume Builder JWT tokens."""
    try:
        return await complete_github_login_callback(body)
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@auth_github_router.delete("", response_model=GitHubDisconnectResponse)
async def disconnect_github_via_auth(current_user: dict = Depends(get_current_user)):
    """Disconnect GitHub, delete encrypted token & profile sync cache, and wipe Supermemory repo memories."""
    return await disconnect_github_oauth(current_user["sub"])


# ── Profile / Private Repository GitHub OAuth ────────────────────────────────

@github_oauth_router.get("/status", response_model=GitHubOAuthStatusResponse)
async def read_github_connection_status(current_user: dict = Depends(get_current_user)):
    """Return masked GitHub connection status, scopes, and explicitly selected repos."""
    return await get_github_oauth_status(current_user["sub"])


@github_oauth_router.post("/start", response_model=GitHubOAuthStartResponse)
async def start_github_repo_connect(
    body: GitHubOAuthStartRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    """Initiate GitHub OAuth authorization bound to the authenticated user."""
    req = body or GitHubOAuthStartRequest()
    try:
        return await start_github_oauth(
            intent="connect_repos",
            user_id=current_user["sub"],
            redirect_uri=req.redirect_uri,
            next_path=req.next_path,
        )
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@github_oauth_router.post("/callback", response_model=GitHubOAuthStatusResponse)
async def complete_github_repo_connect(
    body: GitHubOAuthCallbackRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    """Validate user-bound OAuth state, store encrypted GitHub token, and schedule all-repo sync."""
    try:
        status_resp = await complete_github_connect_callback(current_user["sub"], body)
        if status_resp.connected:
            background_tasks.add_task(run_background_github_sync, current_user["sub"])
        return status_resp
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@github_oauth_router.get("/repos", response_model=GitHubAuthorizedReposResponse)
async def list_user_authorized_repos(
    visibility: Literal["all", "public", "private"] = Query(default="all"),
    current_user: dict = Depends(get_current_user),
):
    """List repositories accessible via the current user's encrypted GitHub token."""
    try:
        return await list_authorized_repositories(
            current_user["sub"],
            visibility=visibility,
        )
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@github_oauth_router.put("/selected-repos", response_model=GitHubOAuthStatusResponse)
async def save_selected_authorized_repos(
    body: GitHubSelectReposRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    """Persist selected repositories and trigger background Groq distillation into Supermemory."""
    try:
        status_resp = await update_selected_repositories(current_user["sub"], body.repositories)
        background_tasks.add_task(run_background_github_sync, current_user["sub"])
        return status_resp
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@github_oauth_router.post("/repos/context", response_model=GitHubRepoContextResponse)
async def preview_authorized_repo_context(
    body: GitHubRepoContextRequest,
    current_user: dict = Depends(get_current_user),
):
    """Fetch ephemeral sanitized repository context without retaining private repo files in DB."""
    try:
        return await fetch_ephemeral_repo_context(current_user["sub"], body.full_name)
    except GitHubOAuthError as exc:
        raise _to_http_exception(exc) from exc


@github_oauth_router.delete("/connection", response_model=GitHubDisconnectResponse)
async def remove_github_connection(current_user: dict = Depends(get_current_user)):
    """Disconnect GitHub, wipe encrypted token and repo selections, and attempt remote revocation."""
    return await disconnect_github_oauth(current_user["sub"])
