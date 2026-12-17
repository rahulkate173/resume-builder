"""
backend/app/routers/templates.py
Lightweight template index endpoints + ephemeral on-demand LaTeX/preview fetching.
Reads metadata strictly from `templates_index.json` without loading `.tex` into memory.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import html
from io import BytesIO
import json
import logging
import re
from typing import Any, Optional
import uuid

import httpx
import pymupdf
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.database import get_db
from app.core.security import get_current_user, get_optional_user
from app.services.latex_templates import (
    get_template_catalog,
    get_template_info,
    is_overleaf_template,
    is_valid_template,
)
from app.services.secrets_service import GroqKeyBlockedError
from app.services.template_loader import (
    TemplateDownloadError,
    is_custom_template_key,
    read_raw_template_tex,
    resolve_custom_template_meta,
    use_template,
)

router = APIRouter(prefix="/api/v1/templates", tags=["templates"])
alias_router = APIRouter(prefix="/api/templates", tags=["templates"])
logger = logging.getLogger(__name__)

_THUMBNAIL_CACHE_HEADER = {"Cache-Control": "public, max-age=604800"}
_UPSTREAM_TIMEOUT_SECONDS = 8.0
_UPSTREAM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.overleaf.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}
_META_IMAGE_PATTERNS = (
    re.compile(r'<meta[^>]+name=["\']image["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']image["\']', re.I),
)


def _encode_pil_image_to_webp(img, max_width: int = 600, quality: int = 75) -> bytes:
    """Resize proportionally and encode a Pillow image to lightweight WebP bytes."""
    from PIL import Image

    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    if max_width > 0 and img.width > max_width:
        new_height = max(1, round(img.height * (max_width / img.width)))
        img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

    buf = BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=6)
    return buf.getvalue()


def _convert_image_bytes_to_webp(
    raw_bytes: bytes,
    fallback_media_type: str = "image/jpeg",
    max_width: int = 600,
    quality: int = 75,
) -> tuple[bytes, str]:
    """Convert raw upstream image bytes to WebP in memory; fall back gracefully."""
    try:
        from PIL import Image

        with Image.open(BytesIO(raw_bytes)) as img:
            return _encode_pil_image_to_webp(img, max_width=max_width, quality=quality), "image/webp"
    except Exception:
        return raw_bytes, fallback_media_type


def _pixmap_to_thumbnail_bytes(
    pix: pymupdf.Pixmap,
    max_width: int = 600,
    quality: int = 75,
) -> tuple[bytes, str]:
    """Convert a PyMuPDF pixmap to WebP (preferred) or JPEG bytes in memory."""
    try:
        from PIL import Image

        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        try:
            return _encode_pil_image_to_webp(img, max_width=max_width, quality=quality), "image/webp"
        finally:
            img.close()
    except Exception:
        return pix.tobytes("jpeg", jpg_quality=80), "image/jpeg"


def _render_pdf_page1_thumbnail(pdf_bytes: bytes) -> tuple[bytes, str] | None:
    """Render page 1 of a PDF in memory at 120 DPI and release memory immediately."""
    doc = None
    pix = None
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if doc.page_count < 1:
            return None
        page = doc.load_page(0)
        pix = page.get_pixmap(dpi=120, alpha=False)
        return _pixmap_to_thumbnail_bytes(pix)
    except Exception as exc:
        logger.debug("PDF page-1 rasterization failed: %s", exc)
        return None
    finally:
        pix = None
        if doc is not None:
            doc.close()


def _render_builtin_thumbnail(template_key: str, info: dict) -> tuple[bytes, str]:
    """Render an authentic 1-page visual preview for a built-in template in memory."""
    doc = pymupdf.open()
    pix = None
    try:
        page = doc.new_page(width=612, height=792)
        is_classic = template_key == "classic"
        is_modern = template_key == "modern"
        is_compact = template_key == "compact"
        body_font = "tiro" if is_classic else "helv"
        accent = (0.09, 0.35, 0.56) if is_modern else (0.12, 0.14, 0.18)

        page.insert_text((44, 58), "ALEX MORGAN", fontname=body_font, fontsize=22, color=accent)
        subtitle = "Staff Software Engineer  |  alex@example.com  |  github.com/alexm  |  San Francisco, CA"
        page.insert_text((44, 76), subtitle, fontname=body_font, fontsize=9.5, color=(0.35, 0.37, 0.42))
        page.draw_line((44, 86), (568, 86), color=accent, width=1.6 if is_modern else 1.0)

        def draw_section(x: float, y: float, w: float, heading: str, lines: list[tuple[str, bool]]) -> float:
            page.insert_text((x, y), heading.upper(), fontname=body_font, fontsize=10.5, color=accent)
            page.draw_line((x, y + 4), (x + w, y + 4), color=(0.72, 0.74, 0.78), width=0.6)
            cursor = y + 20
            for text, bold_ish in lines:
                page.insert_text(
                    (x, cursor),
                    text,
                    fontname=body_font,
                    fontsize=9.2 if bold_ish else 8.6,
                    color=(0.12, 0.14, 0.18) if bold_ish else (0.28, 0.30, 0.35),
                )
                cursor += 13
            return cursor + 8

        if is_compact:
            y_left = draw_section(
                44,
                112,
                252,
                "Experience",
                [
                    ("Stripe — Staff Backend Engineer (2022–Present)", True),
                    ("• Cut p99 API latency by 42% across Go/Python.", False),
                    ("• Scaled ledger pipeline to 18k req/min SLA.", False),
                    ("Vercel — Software Engineer (2020–2022)", True),
                    ("• Built edge cache invalidation (-35% deploy).", False),
                ],
            )
            draw_section(
                44,
                y_left,
                252,
                "Projects",
                [
                    ("Distributed Job Queue (Rust, gRPC)", True),
                    ("• Deterministic scheduler <5ms dispatch.", False),
                ],
            )
            y_right = draw_section(
                316,
                112,
                252,
                "Skills",
                [
                    ("Python, TypeScript, Go, Rust, SQL", True),
                    ("FastAPI, React, PostgreSQL, Redis, K8s", False),
                ],
            )
            draw_section(
                316,
                y_right,
                252,
                "Education",
                [
                    ("UC Berkeley — B.S. EECS (3.9/4.0)", True),
                    ("2016–2020 · Regents Scholar", False),
                ],
            )
        else:
            y = draw_section(
                44,
                112,
                524,
                "Summary",
                [
                    (str(info.get("description") or "Production backend and distributed systems engineer."), False),
                ],
            )
            y = draw_section(
                44,
                y,
                524,
                "Experience",
                [
                    ("Stripe — Staff Backend Engineer                                                  2022 – Present", True),
                    ("• Reduced p99 payment API latency by 42% across distributed Go and Python services.", False),
                    ("• Architected idempotent ledger pipeline handling 18k requests/min with 99.99% SLA.", False),
                    ("Vercel — Software Engineer                                                        2020 – 2022", True),
                    ("• Built edge build cache invalidation cutting median deployment time by 35%.", False),
                ],
            )
            y = draw_section(
                44,
                y,
                524,
                "Projects",
                [
                    ("Distributed Job Queue | Rust, Redis, gRPC", True),
                    ("• Implemented work-stealing task scheduler with sub-5ms dispatch overhead.", False),
                ],
            )
            y = draw_section(
                44,
                y,
                524,
                "Education",
                [
                    ("University of California, Berkeley — B.S. in EECS (GPA 3.9/4.0)                   2016 – 2020", True),
                ],
            )
            draw_section(
                44,
                y,
                524,
                "Technical Skills",
                [
                    ("Languages: Python, TypeScript, Go, Rust, SQL   |   Systems: FastAPI, React, PostgreSQL, Docker", False),
                ],
            )

        pix = page.get_pixmap(dpi=120, alpha=False)
        return _pixmap_to_thumbnail_bytes(pix)
    finally:
        pix = None
        doc.close()


def _extract_overleaf_meta_image(page_html: str) -> str | None:
    """Extract and HTML-unescape Overleaf's template preview image URL."""
    for pattern in _META_IMAGE_PATTERNS:
        match = pattern.search(page_html)
        if not match:
            continue
        candidate = html.unescape(match.group(1)).strip()
        if candidate and "overleaf_og_logo" not in candidate.lower():
            return candidate
    return None


async def _fetch_overleaf_thumbnail(template_key: str, info: dict) -> tuple[bytes, str] | None:
    """Try Overleaf's upstream thumbnail image first, then rasterize pdf_url page 1 in memory."""
    source_url = str(info.get("source_url") or info.get("overleaf_url") or "").strip()
    pdf_url = str(info.get("pdf_url") or "").strip()
    if not pdf_url and source_url.startswith("https://www.overleaf.com/"):
        pdf_url = f"{source_url.rstrip('/')}.pdf"

    async with httpx.AsyncClient(
        timeout=_UPSTREAM_TIMEOUT_SECONDS,
        follow_redirects=True,
        headers=_UPSTREAM_HEADERS,
    ) as client:
        # 1. Try direct external thumbnail_url if configured, else extract from Overleaf page meta.
        image_url = ""
        configured_thumb = str(info.get("thumbnail_url") or "").strip()
        if configured_thumb.startswith(("https://", "http://")):
            image_url = html.unescape(configured_thumb)
        elif source_url.startswith(("https://", "http://")):
            try:
                page_resp = await client.get(source_url)
                if page_resp.is_success:
                    image_url = _extract_overleaf_meta_image(page_resp.text) or ""
                else:
                    logger.warning(
                        "Overleaf template page returned %s for %s (%s)",
                        page_resp.status_code,
                        template_key,
                        source_url,
                    )
            except Exception as exc:
                logger.warning("Overleaf template page fetch failed for %s: %s", template_key, exc)

        if image_url:
            try:
                img_resp = await client.get(image_url)
                ct = (img_resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                if img_resp.is_success and len(img_resp.content) > 500 and (not ct or ct.startswith("image/")):
                    fallback_ct = ct if ct.startswith("image/") else "image/jpeg"
                    return _convert_image_bytes_to_webp(img_resp.content, fallback_media_type=fallback_ct)
                logger.warning(
                    "Overleaf upstream thumbnail returned %s (%s) for %s",
                    img_resp.status_code,
                    ct or "unknown",
                    template_key,
                )
            except Exception as exc:
                logger.warning("Overleaf upstream thumbnail fetch failed for %s: %s", template_key, exc)

        # 2. Fallback: download pdf_url in memory (8s timeout), render page 1 at dpi=120, drop buffer.
        if pdf_url.startswith(("https://", "http://")):
            pdf_bytes: bytes | None = None
            try:
                pdf_resp = await client.get(pdf_url)
                if pdf_resp.is_success and b"%PDF-" in pdf_resp.content[:1024]:
                    pdf_bytes = pdf_resp.content
                else:
                    logger.warning(
                        "Overleaf PDF fallback returned %s for %s (%s)",
                        pdf_resp.status_code,
                        template_key,
                        pdf_url,
                    )
            except Exception as exc:
                logger.warning("Overleaf PDF fallback fetch failed for %s: %s", template_key, exc)

            if pdf_bytes:
                try:
                    rendered = _render_pdf_page1_thumbnail(pdf_bytes)
                    if rendered is not None:
                        return rendered
                finally:
                    del pdf_bytes

    return None


async def _serve_template_thumbnail(template_key: str) -> Response:
    """Shared handler returning cached WebP/JPEG thumbnail without touching server disk."""
    cleaned = template_key.strip().lower()
    if not is_valid_template(cleaned):
        raise HTTPException(status_code=404, detail="Template not found.")

    info = get_template_info(cleaned)
    if not is_overleaf_template(cleaned):
        content, media_type = _render_builtin_thumbnail(cleaned, info)
        return Response(content=content, media_type=media_type, headers=_THUMBNAIL_CACHE_HEADER)

    result = await _fetch_overleaf_thumbnail(cleaned, info)
    if result is None:
        raise HTTPException(status_code=404, detail="Preview thumbnail not found.")

    content, media_type = result
    return Response(content=content, media_type=media_type, headers=_THUMBNAIL_CACHE_HEADER)


_MAX_UPLOAD_BYTES = 8 * 1024 * 1024
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


class CustomTemplateUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    description: Optional[str] = Field(default=None, max_length=280)
    tag: Optional[str] = Field(default=None, max_length=24)
    tags: Optional[list[str]] = None
    latex_source: Optional[str] = Field(default=None, min_length=20, max_length=100_000)
    recompile_preview: bool = True


def _serialize_custom_template(doc: dict[str, Any], *, include_latex: bool = False) -> dict[str, Any]:
    key = str(doc.get("template_key") or doc.get("key") or "")
    thumb_b64 = str(doc.get("preview_thumbnail_base64") or "")
    thumbnail_url = (
        f"data:image/webp;base64,{thumb_b64}"
        if thumb_b64
        else f"/api/v1/templates/custom/{key}/thumbnail"
    )
    created_at = doc.get("created_at")
    updated_at = doc.get("updated_at")
    payload: dict[str, Any] = {
        "id": key,
        "key": key,
        "name": doc.get("name") or "Custom Template",
        "label": doc.get("label") or doc.get("name") or "Custom Template",
        "category": "Custom",
        "tag": doc.get("tag") or "Custom",
        "tags": doc.get("tags") or ["Custom"],
        "description": doc.get("description") or "",
        "source": "custom",
        "source_type": doc.get("source_type") or "text",
        "page": 0,
        "author": "You",
        "documentclass": doc.get("documentclass") or "article",
        "thumbnail_url": thumbnail_url,
        "has_latex": True,
        "has_pdf": bool(doc.get("preview_pdf_base64")),
        "compiled_ok": bool(doc.get("compiled_ok", False)),
        "compile_error": doc.get("compile_error") or "",
        "model_used": doc.get("model_used") or "",
        "source_notes": doc.get("source_notes") or "",
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else created_at,
        "updated_at": updated_at.isoformat() if isinstance(updated_at, datetime) else updated_at,
    }
    if include_latex:
        payload["latex_source"] = doc.get("latex_source") or ""
        payload["sample_latex"] = doc.get("sample_latex") or ""
    return payload


async def _load_user_custom_templates(user_id: Optional[str]) -> list[dict[str, Any]]:
    if not user_id:
        return []
    try:
        db = get_db()
        docs = (
            await db.user_templates.find(
                {"user_id": user_id},
                {"preview_pdf_base64": 0, "latex_source": 0, "sample_latex": 0},
            )
            .sort("created_at", -1)
            .to_list(length=100)
        )
        return [_serialize_custom_template(doc, include_latex=False) for doc in docs]
    except RuntimeError:
        return []


@router.get("")
@alias_router.get("")
async def list_templates(
    q: Optional[str] = Query(default=None, max_length=120),
    page: Optional[int] = Query(default=None, ge=1, le=50),
    source: Optional[str] = Query(default=None),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Return built-in, Overleaf, and authenticated user's custom CV templates."""
    catalog = get_template_catalog()
    built_in = list(catalog["built_in"])
    overleaf = list(catalog["overleaf"])
    custom = (
        await _load_user_custom_templates(current_user.get("sub"))
        if current_user and current_user.get("sub")
        else []
    )

    if source == "built_in":
        overleaf = []
        custom = []
    elif source == "overleaf":
        built_in = []
        custom = []
    elif source == "custom":
        built_in = []
        overleaf = []

    if page is not None:
        built_in = []
        custom = []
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
        custom = [
            item for item in custom
            if needle in (item.get("label") or "").lower()
            or needle in (item.get("name") or "").lower()
            or needle in (item.get("description") or "").lower()
            or needle in (item.get("documentclass") or "").lower()
            or any(needle in str(t).lower() for t in (item.get("tags") or []))
        ]

    payload = {
        "built_in": built_in,
        "overleaf": overleaf,
        "custom": custom,
        "total": len(built_in) + len(overleaf) + len(custom),
    }
    return Response(
        content=json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        media_type="application/json",
    )


@router.get("/custom")
@alias_router.get("/custom")
async def list_custom_templates(current_user: dict = Depends(get_current_user)):
    """List the authenticated user's custom LaTeX templates."""
    items = await _load_user_custom_templates(current_user["sub"])
    return {"templates": items, "total": len(items)}


@router.post("/custom/generate", status_code=status.HTTP_201_CREATED)
@alias_router.post("/custom/generate", status_code=status.HTTP_201_CREATED)
async def generate_custom_template(
    file: Optional[UploadFile] = File(default=None),
    pasted_text: str = Form(default=""),
    name: str = Form(default=""),
    style_notes: str = Form(default=""),
    compile_preview: bool = Form(default=True),
    current_user: dict = Depends(get_current_user),
):
    """Generate a reusable LaTeX template from an online resume screenshot, PDF, or copied text via Groq."""
    from app.agents.template_generator_agent import (
        TemplateGenerationError,
        generate_latex_template_with_groq,
    )

    user_id = current_user["sub"]
    image_bytes: Optional[bytes] = None
    image_mime = "image/png"
    pdf_bytes: Optional[bytes] = None
    source_type = "text"

    if file is not None and file.filename:
        raw_bytes = await file.read()
        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="Uploaded file exceeds 8 MB limit.")
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        fname_low = file.filename.lower()
        ctype = (file.content_type or "").lower()
        ext = "." + fname_low.rsplit(".", 1)[-1] if "." in fname_low else ""

        if ctype == "application/pdf" or ext == ".pdf" or raw_bytes[:5] == b"%PDF-":
            pdf_bytes = raw_bytes
            source_type = "pdf"
        elif ctype.startswith("image/") or ext in _ALLOWED_IMAGE_EXTS:
            image_bytes = raw_bytes
            image_mime = ctype if ctype.startswith("image/") else "image/png"
            source_type = "screenshot"
        elif ctype.startswith("text/") or ext in {".txt", ".tex", ".md", ".html"}:
            decoded = raw_bytes.decode("utf-8", errors="ignore")
            pasted_text = f"{pasted_text}\n{decoded}".strip()
        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported file type. Upload a PNG/JPG/WEBP screenshot, PDF, or text/LaTeX file.",
            )

    try:
        generated = await generate_latex_template_with_groq(
            user_id=user_id,
            source_type=source_type,
            image_bytes=image_bytes,
            image_mime=image_mime,
            pdf_bytes=pdf_bytes,
            pasted_text=pasted_text,
            template_name=name,
            style_notes=style_notes,
            compile_preview=compile_preview,
        )
    except GroqKeyBlockedError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except TemplateGenerationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    now = datetime.now(timezone.utc)
    template_key = f"custom-{uuid.uuid4().hex[:10]}"
    doc: dict[str, Any] = {
        "user_id": user_id,
        "template_key": template_key,
        "name": generated.name,
        "label": generated.label,
        "description": generated.description,
        "tag": generated.tag,
        "tags": generated.tags,
        "documentclass": generated.documentclass,
        "source": "custom",
        "source_type": generated.source_type,
        "source_notes": (style_notes or "").strip()[:500],
        "latex_source": generated.latex_source,
        "sample_latex": generated.sample_latex,
        "model_used": generated.model_used,
        "compiled_ok": generated.compiled_ok,
        "compile_error": generated.compile_error[:400] if generated.compile_error else "",
        "preview_pdf_base64": base64.b64encode(generated.pdf_bytes).decode("ascii")
        if generated.pdf_bytes
        else None,
        "preview_thumbnail_base64": base64.b64encode(generated.thumbnail_bytes).decode("ascii")
        if generated.thumbnail_bytes
        else None,
        "created_at": now,
        "updated_at": now,
    }

    db = get_db()
    await db.user_templates.insert_one(doc)
    return _serialize_custom_template(doc, include_latex=True)


@router.get("/custom/{template_key}")
@alias_router.get("/custom/{template_key}")
async def get_custom_template_detail(
    template_key: str,
    current_user: dict = Depends(get_current_user),
):
    """Fetch a single custom template owned by the user, including its LaTeX source."""
    cleaned = template_key.strip().lower()
    doc = await resolve_custom_template_meta(cleaned, current_user["sub"])
    if not doc:
        raise HTTPException(status_code=404, detail="Custom template not found.")
    return _serialize_custom_template(doc, include_latex=True)


@router.put("/custom/{template_key}")
@alias_router.put("/custom/{template_key}")
async def update_custom_template(
    template_key: str,
    body: CustomTemplateUpdateRequest,
    current_user: dict = Depends(get_current_user),
):
    """Update a user's custom template metadata or LaTeX source and refresh preview artifacts."""
    from app.agents.template_generator_agent import (
        _infer_documentclass,
        _sanitize_latex_template,
        compile_and_thumbnail_template,
    )

    cleaned = template_key.strip().lower()
    db = get_db()
    existing = await db.user_templates.find_one(
        {"user_id": current_user["sub"], "template_key": cleaned}
    )
    if not existing:
        raise HTTPException(status_code=404, detail="Custom template not found.")

    updates: dict[str, Any] = {"updated_at": datetime.now(timezone.utc)}
    if body.name is not None:
        trimmed = body.name.strip()
        updates["name"] = trimmed
        updates["label"] = trimmed[:36]
    if body.description is not None:
        updates["description"] = body.description.strip()
    if body.tag is not None:
        updates["tag"] = body.tag.strip() or "Custom"
    if body.tags is not None:
        updates["tags"] = [t.strip() for t in body.tags if t.strip()][:5] or ["Custom"]

    latex_changed = False
    if body.latex_source is not None:
        sanitized = _sanitize_latex_template(body.latex_source)
        updates["latex_source"] = sanitized
        updates["documentclass"] = _infer_documentclass(sanitized)
        latex_changed = True

    effective_latex = updates.get("latex_source", existing.get("latex_source", ""))
    effective_name = updates.get("name", existing.get("name", "Custom Template"))
    effective_desc = updates.get("description", existing.get("description", ""))

    if (latex_changed or body.recompile_preview) and effective_latex:
        sample_latex, compiled_ok, compile_err, pdf_bytes, thumb_bytes = (
            await compile_and_thumbnail_template(
                effective_latex,
                name=effective_name,
                description=effective_desc,
            )
        )
        updates["sample_latex"] = sample_latex
        updates["compiled_ok"] = compiled_ok
        updates["compile_error"] = compile_err[:400] if compile_err else ""
        updates["preview_pdf_base64"] = (
            base64.b64encode(pdf_bytes).decode("ascii") if pdf_bytes else None
        )
        updates["preview_thumbnail_base64"] = (
            base64.b64encode(thumb_bytes).decode("ascii") if thumb_bytes else None
        )

    await db.user_templates.update_one(
        {"user_id": current_user["sub"], "template_key": cleaned},
        {"$set": updates},
    )
    updated = await db.user_templates.find_one(
        {"user_id": current_user["sub"], "template_key": cleaned}
    )
    return _serialize_custom_template(updated or {**existing, **updates}, include_latex=True)


@router.delete("/custom/{template_key}", status_code=status.HTTP_204_NO_CONTENT)
@alias_router.delete("/custom/{template_key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_custom_template(
    template_key: str,
    current_user: dict = Depends(get_current_user),
):
    """Delete a user's custom template."""
    cleaned = template_key.strip().lower()
    db = get_db()
    res = await db.user_templates.delete_one(
        {"user_id": current_user["sub"], "template_key": cleaned}
    )
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Custom template not found.")


@router.get("/custom/{template_key}/thumbnail")
@alias_router.get("/custom/{template_key}/thumbnail")
async def get_custom_template_thumbnail(
    template_key: str,
    current_user: dict = Depends(get_current_user),
):
    """Serve WebP thumbnail preview for a user's custom template."""
    cleaned = template_key.strip().lower()
    doc = await resolve_custom_template_meta(cleaned, current_user["sub"])
    if not doc:
        raise HTTPException(status_code=404, detail="Custom template not found.")
    thumb_b64 = doc.get("preview_thumbnail_base64")
    if thumb_b64:
        return Response(content=base64.b64decode(thumb_b64), media_type="image/webp")

    from app.agents.template_generator_agent import _render_fallback_thumbnail_from_latex

    thumb = _render_fallback_thumbnail_from_latex(
        name=doc.get("name", "Custom Template"),
        description=doc.get("description", ""),
    )
    return Response(content=thumb, media_type="image/webp")


@router.get("/custom/{template_key}/preview-pdf")
@alias_router.get("/custom/{template_key}/preview-pdf")
async def get_custom_template_preview_pdf(
    template_key: str,
    current_user: dict = Depends(get_current_user),
):
    """Serve compiled sample PDF preview for a user's custom template."""
    cleaned = template_key.strip().lower()
    doc = await resolve_custom_template_meta(cleaned, current_user["sub"])
    if not doc:
        raise HTTPException(status_code=404, detail="Custom template not found.")

    pdf_b64 = doc.get("preview_pdf_base64")
    if pdf_b64:
        pdf_bytes = base64.b64decode(pdf_b64)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{cleaned}.pdf"'},
        )

    from app.agents.template_generator_agent import compile_and_thumbnail_template

    sample_latex, compiled_ok, compile_err, pdf_bytes, thumb_bytes = (
        await compile_and_thumbnail_template(
            doc.get("latex_source", ""),
            name=doc.get("name", "Custom Template"),
            description=doc.get("description", ""),
        )
    )
    if compiled_ok and pdf_bytes:
        try:
            db = get_db()
            await db.user_templates.update_one(
                {"user_id": current_user["sub"], "template_key": cleaned},
                {
                    "$set": {
                        "sample_latex": sample_latex,
                        "compiled_ok": True,
                        "compile_error": "",
                        "preview_pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                        "preview_thumbnail_base64": base64.b64encode(thumb_bytes).decode("ascii"),
                    }
                },
            )
        except RuntimeError:
            pass
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{cleaned}.pdf"'},
        )

    raise HTTPException(
        status_code=502,
        detail=compile_err or "Could not compile custom template PDF preview right now.",
    )


@router.get("/{template_key}")
@alias_router.get("/{template_key}")
async def get_template_detail(
    template_key: str,
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Fetch selected template details + LaTeX source (supports built-in, Overleaf, and custom templates)."""
    cleaned = template_key.strip().lower()
    if is_custom_template_key(cleaned):
        if not current_user or not current_user.get("sub"):
            raise HTTPException(status_code=401, detail="Authentication required for custom templates.")
        doc = await resolve_custom_template_meta(cleaned, current_user["sub"])
        if not doc:
            raise HTTPException(status_code=404, detail="Custom template not found.")
        return _serialize_custom_template(doc, include_latex=True)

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


@router.get("/{template_key}/thumbnail")
@alias_router.get("/{template_key}/thumbnail")
async def get_template_thumbnail(template_key: str):
    """Return lightweight WebP/JPEG thumbnail on demand without persisting to server disk."""
    return await _serve_template_thumbnail(template_key)


@router.get("/{template_key}/preview-image")
@alias_router.get("/{template_key}/preview-image")
async def get_template_preview_image(template_key: str):
    """Backwards-compatible alias for `/{template_key}/thumbnail`."""
    return await _serve_template_thumbnail(template_key)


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
