"""
backend/app/routers/templates.py
Lightweight template index endpoints + ephemeral on-demand LaTeX/preview fetching.
Reads metadata strictly from `templates_index.json` without loading `.tex` into memory.
"""

from __future__ import annotations

import json
import re
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.services.latex_templates import (
    get_template_catalog,
    get_template_info,
    is_overleaf_template,
    is_valid_template,
)
from app.services.template_loader import (
    TemplateDownloadError,
    read_raw_template_tex,
    use_template,
)

router = APIRouter(prefix="/api/v1/templates", tags=["templates"])
alias_router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.get("")
@alias_router.get("")
async def list_templates(
    q: Optional[str] = Query(default=None, max_length=120),
    page: Optional[int] = Query(default=None, ge=1, le=50),
    source: Optional[str] = Query(default=None),
):
    """Return built-in and Overleaf CV template catalog strictly from templates_index.json."""
    catalog = get_template_catalog()
    built_in = list(catalog["built_in"])
    overleaf = list(catalog["overleaf"])

    if source == "built_in":
        overleaf = []
    elif source == "overleaf":
        built_in = []

    if page is not None:
        built_in = []
        overleaf = [item for item in overleaf if item.get("page") == page]

    if q and q.strip():
        needle = q.strip().lower()
        built_in = [
            item for item in built_in
            if needle in (item.get("label") or "").lower()
            or needle in (item.get("name") or "").lower()
            or needle in (item.get("description") or "").lower()
            or needle in (item.get("tag") or "").lower()
        ]
        overleaf = [
            item for item in overleaf
            if needle in (item.get("label") or "").lower()
            or needle in (item.get("name") or "").lower()
            or needle in (item.get("author") or "").lower()
            or needle in (item.get("description") or "").lower()
            or needle in (item.get("documentclass") or "").lower()
            or any(needle in str(t).lower() for t in (item.get("tags") or []))
        ]

    payload = {
        "built_in": built_in,
        "overleaf": overleaf,
        "total": len(built_in) + len(overleaf),
    }
    return Response(
        content=json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        media_type="application/json",
    )


@router.get("/{template_key}")
@alias_router.get("/{template_key}")
async def get_template_detail(template_key: str):
    """Ephemerally download ONLY the selected template, read its LaTeX source, and delete temp files."""
    cleaned = template_key.strip().lower()
    if not is_valid_template(cleaned):
        raise HTTPException(status_code=404, detail="Template not found.")
    info = dict(get_template_info(cleaned))
    info.pop("template", None)
    info["key"] = cleaned
    try:
        async with use_template(cleaned) as temp_dir:
            info["latex_source"] = read_raw_template_tex(temp_dir)
    except TemplateDownloadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return info


@router.get("/{template_key}/preview-image")
@alias_router.get("/{template_key}/preview-image")
async def get_template_preview_image(template_key: str):
    """Stream Overleaf template thumbnail JPEG on demand without persisting to disk."""
    cleaned = template_key.strip().lower()
    if not is_overleaf_template(cleaned):
        raise HTTPException(status_code=404, detail="Preview image not available for this template.")
    info = get_template_info(cleaned)
    source_url = str(info.get("source_url") or info.get("overleaf_url") or "")
    if source_url:
        try:
            async with httpx.AsyncClient(
                timeout=10.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0"},
            ) as client:
                page_resp = await client.get(source_url)
                if page_resp.is_success:
                    match = re.search(
                        r'<meta[^>]+name=["\']image["\'][^>]+content=["\']([^"\']+)["\']',
                        page_resp.text,
                    )
                    if match:
                        img_resp = await client.get(match.group(1))
                        if img_resp.is_success and len(img_resp.content) > 500:
                            return Response(
                                content=img_resp.content,
                                media_type="image/jpeg",
                                headers={"Cache-Control": "public, max-age=3600"},
                            )
        except Exception:
            pass

    raise HTTPException(status_code=404, detail="Preview image not found.")


@router.get("/{template_key}/preview-pdf")
@alias_router.get("/{template_key}/preview-pdf")
async def get_template_preview_pdf(template_key: str):
    """Stream Overleaf template PDF inline without persisting to disk."""
    cleaned = template_key.strip().lower()
    if not is_overleaf_template(cleaned):
        raise HTTPException(status_code=404, detail="PDF preview is only available for Overleaf templates.")
    info = get_template_info(cleaned)
    pdf_url = str(info.get("pdf_url") or "")
    if not pdf_url:
        raise HTTPException(status_code=404, detail="PDF URL not available for this template.")

    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as client:
            resp = await client.get(pdf_url)
            if resp.is_success and b"%PDF-" in resp.content[:1024]:
                return Response(
                    content=resp.content,
                    media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{cleaned}.pdf"'},
                )
    except Exception:
        pass

    raise HTTPException(status_code=502, detail="Could not fetch Overleaf PDF preview right now.")
