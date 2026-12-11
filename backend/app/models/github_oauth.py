"""
backend/app/models/github_oauth.py
Pydantic v2 schemas for GitHub OAuth login, private repository authorization,
explicit repository selection, ephemeral context preview, and disconnection.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

GitHubOAuthStatus = Literal["not_configured", "active", "revoked", "insufficient_scope"]
GitHubOAuthIntent = Literal["login", "connect_repos"]

_REPO_FULL_NAME_RE = r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"


class GitHubOAuthStartRequest(BaseModel):
    redirect_uri: Optional[str] = Field(default=None, max_length=512)
    next_path: Optional[str] = Field(default=None, max_length=200)


class GitHubOAuthStartResponse(BaseModel):
    authorize_url: str
    state: str
    intent: GitHubOAuthIntent
    requested_scopes: list[str]
    scope_explanation: str


class GitHubOAuthCallbackRequest(BaseModel):
    code: Optional[str] = Field(default=None, max_length=512)
    state: str = Field(..., min_length=8, max_length=512)
    error: Optional[str] = Field(default=None, max_length=120)
    error_description: Optional[str] = Field(default=None, max_length=512)


class SelectedGitHubRepo(BaseModel):
    full_name: str = Field(..., min_length=3, max_length=200, pattern=_REPO_FULL_NAME_RE)
    name: str = Field(default="", max_length=120)
    private: bool = False
    url: str = Field(default="", max_length=512)
    description: str = Field(default="", max_length=1000)
    language: str = Field(default="", max_length=80)
    topics: list[str] = Field(default_factory=list)
    stars: int = Field(default=0, ge=0)

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        return value.strip()


class GitHubOAuthStatusResponse(BaseModel):
    oauth_configured: bool = False
    connected: bool = False
    status: GitHubOAuthStatus = "not_configured"
    status_reason: Optional[str] = None
    github_login: str = ""
    avatar_url: str = ""
    masked_token: str = ""
    token_fingerprint: str = ""
    granted_scopes: list[str] = Field(default_factory=list)
    has_private_repo_access: bool = False
    selected_repos: list[SelectedGitHubRepo] = Field(default_factory=list)
    connected_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    revocation_url: str = "https://github.com/settings/applications"
    retention_policy: str = (
        "Only encrypted OAuth tokens and your explicitly selected repository identifiers are saved. "
        "Private repository READMEs and metadata are fetched ephemerally for resume generation and never retained raw."
    )


class GitHubLoginTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    is_new_user: bool = False
    github_login: str = ""
    next_path: str = "/dashboard"


class GitHubAuthorizedRepoItem(BaseModel):
    id: int = 0
    name: str
    full_name: str
    description: str = ""
    url: str = ""
    language: str = ""
    topics: list[str] = Field(default_factory=list)
    stars: int = 0
    fork: bool = False
    private: bool = False
    updated_at: Optional[str] = None
    default_branch: str = ""
    selected: bool = False


class GitHubAuthorizedReposResponse(BaseModel):
    repositories: list[GitHubAuthorizedRepoItem] = Field(default_factory=list)
    github_login: str = ""
    granted_scopes: list[str] = Field(default_factory=list)
    has_private_repo_access: bool = False
    missing_permissions: bool = False
    warning: str = ""


class GitHubSelectReposRequest(BaseModel):
    repositories: list[SelectedGitHubRepo] = Field(default_factory=list, max_length=20)


class GitHubRepoContextRequest(BaseModel):
    full_name: str = Field(..., min_length=3, max_length=200, pattern=_REPO_FULL_NAME_RE)


class GitHubRepoContextResponse(BaseModel):
    full_name: str
    name: str
    private: bool
    url: str
    description: str = ""
    language: str = ""
    languages: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    stars: int = 0
    context_summary: str = ""
    retained_in_db: bool = False


class GitHubDisconnectResponse(BaseModel):
    disconnected: bool = True
    github_revoked_remotely: bool = False
    message: str
    revocation_url: str = "https://github.com/settings/applications"
