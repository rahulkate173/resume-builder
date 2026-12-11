"""
backend/app/routers/secrets.py
Per-user Gemini API key management and token/block observability endpoints.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.config import get_settings
from app.core.security import get_current_user
from app.models.secret import (
    GeminiSecretPatchRequest,
    GeminiSecretStatusResponse,
    GeminiSecretUpsertRequest,
    GitHubOAuthSecretStatusResponse,
    GroqSecretPatchRequest,
    GroqSecretStatusResponse,
    GroqSecretUpsertRequest,
    ObservabilityResponse,
    SupermemorySecretPatchRequest,
    SupermemorySecretStatusResponse,
    SupermemorySecretUpsertRequest,
)
from app.services.github_oauth_service import (
    disconnect_github_oauth,
    get_github_oauth_status,
)
from app.services.secrets_service import (
    delete_gemini_secret,
    delete_groq_secret,
    delete_supermemory_secret,
    get_gemini_observability,
    get_gemini_secret_status,
    get_groq_secret_status,
    get_supermemory_secret_status,
    patch_gemini_secret,
    patch_groq_secret,
    patch_supermemory_secret,
    reactivate_gemini_secret,
    upsert_gemini_secret,
    upsert_groq_secret,
    upsert_supermemory_secret,
)

router = APIRouter(prefix="/api/v1/secrets", tags=["secrets"])


@router.get("/gemini", response_model=GeminiSecretStatusResponse)
async def read_gemini_secret(current_user: dict = Depends(get_current_user)):
    """Return masked status and usage metrics for the current user's Gemini API key."""
    return await get_gemini_secret_status(current_user["sub"])


@router.put("/gemini", response_model=GeminiSecretStatusResponse)
async def save_gemini_secret(
    body: GeminiSecretUpsertRequest,
    current_user: dict = Depends(get_current_user),
):
    """Save or replace the user's Gemini API key and reset any active block state."""
    return await upsert_gemini_secret(current_user["sub"], body)


@router.patch("/gemini", response_model=GeminiSecretStatusResponse)
async def update_gemini_secret(
    body: GeminiSecretPatchRequest,
    current_user: dict = Depends(get_current_user),
):
    """Partially update the user's Gemini secret (replace key, edit label, or adjust quota limit)."""
    updated = await patch_gemini_secret(current_user["sub"], body)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Gemini API key configured yet. Add an API key first.",
        )
    return updated


@router.post("/gemini/reactivate", response_model=GeminiSecretStatusResponse)
async def reactivate_gemini_key(current_user: dict = Depends(get_current_user)):
    """Clear a temporary block state so the existing Gemini API key can be tried again."""
    updated = await reactivate_gemini_secret(current_user["sub"])
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Gemini API key configured.",
        )
    return updated


@router.delete("/gemini", status_code=status.HTTP_204_NO_CONTENT)
async def remove_gemini_secret(current_user: dict = Depends(get_current_user)):
    """Delete the user's stored Gemini API key."""
    await delete_gemini_secret(current_user["sub"])


# ── Groq API Key ─────────────────────────────────────────────────────────────


@router.get("/groq", response_model=GroqSecretStatusResponse)
async def read_groq_secret(current_user: dict = Depends(get_current_user)):
    """Return masked status and model for the current user's Groq API key."""
    return await get_groq_secret_status(current_user["sub"])


@router.put("/groq", response_model=GroqSecretStatusResponse)
async def save_groq_secret(
    body: GroqSecretUpsertRequest,
    current_user: dict = Depends(get_current_user),
):
    """Save or replace the user's Groq API key and model."""
    return await upsert_groq_secret(current_user["sub"], body)


@router.patch("/groq", response_model=GroqSecretStatusResponse)
async def update_groq_secret(
    body: GroqSecretPatchRequest,
    current_user: dict = Depends(get_current_user),
):
    """Partially update the user's Groq secret (replace key, edit label, or model)."""
    updated = await patch_groq_secret(current_user["sub"], body)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Groq API key configured yet. Add an API key first.",
        )
    return updated


@router.delete("/groq", status_code=status.HTTP_204_NO_CONTENT)
async def remove_groq_secret(current_user: dict = Depends(get_current_user)):
    """Delete the user's stored Groq API key."""
    await delete_groq_secret(current_user["sub"])


# ── Supermemory API Key ──────────────────────────────────────────────────────


@router.get("/supermemory", response_model=SupermemorySecretStatusResponse)
async def read_supermemory_secret(current_user: dict = Depends(get_current_user)):
    """Return masked status for the current user's Supermemory API key."""
    return await get_supermemory_secret_status(current_user["sub"])


@router.put("/supermemory", response_model=SupermemorySecretStatusResponse)
async def save_supermemory_secret(
    body: SupermemorySecretUpsertRequest,
    current_user: dict = Depends(get_current_user),
):
    """Save or replace the user's encrypted Supermemory API key."""
    return await upsert_supermemory_secret(current_user["sub"], body)


@router.patch("/supermemory", response_model=SupermemorySecretStatusResponse)
async def update_supermemory_secret(
    body: SupermemorySecretPatchRequest,
    current_user: dict = Depends(get_current_user),
):
    """Partially update the user's Supermemory secret (replace key or edit label)."""
    updated = await patch_supermemory_secret(current_user["sub"], body)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Supermemory API key configured yet. Add an API key first.",
        )
    return updated


@router.delete("/supermemory", status_code=status.HTTP_204_NO_CONTENT)
async def remove_supermemory_secret(current_user: dict = Depends(get_current_user)):
    """Delete the user's stored Supermemory API key."""
    await delete_supermemory_secret(current_user["sub"])


# ── GitHub OAuth Token Secret ────────────────────────────────────────────────


@router.get("/github-oauth", response_model=GitHubOAuthSecretStatusResponse)
async def read_github_oauth_secret(current_user: dict = Depends(get_current_user)):
    """Return masked status for the current user's encrypted GitHub OAuth token."""
    st = await get_github_oauth_status(current_user["sub"])
    return GitHubOAuthSecretStatusResponse(
        connected=st.connected,
        status=st.status,
        status_reason=st.status_reason,
        github_login=st.github_login,
        masked_token=st.masked_token,
        token_fingerprint=st.token_fingerprint,
        granted_scopes=st.granted_scopes,
        has_private_repo_access=st.has_private_repo_access,
        server_fallback_available=get_settings().has_github,
        updated_at=st.updated_at,
    )


@router.delete("/github-oauth", status_code=status.HTTP_204_NO_CONTENT)
async def remove_github_oauth_secret(current_user: dict = Depends(get_current_user)):
    """Disconnect GitHub OAuth and delete the encrypted token + cached memories."""
    await disconnect_github_oauth(current_user["sub"])


@router.get("/observability", response_model=ObservabilityResponse)
async def read_gemini_observability(
    scope: Literal["all", "current"] = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
):
    """Return token consumption, block events, agent breakdown, and key rotation history."""
    return await get_gemini_observability(
        current_user["sub"],
        scope=scope,
        limit=limit,
    )
