"""Tests for Groq-generated custom templates, CRUD, previews, and pipeline staging."""

from __future__ import annotations

from io import BytesIO
import json
import uuid
from unittest.mock import AsyncMock, patch

import pymupdf
import pytest

from app.agents import template_generator_agent
from app.agents.verifier_agent import compute_resume_evals
from app.services.template_loader import read_loaded_template_tex, use_user_template


_VALID_LATEX = r"""
\documentclass[10pt,letterpaper]{article}
\usepackage[margin=0.5in]{geometry}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\newcommand{\resumeItem}[1]{\item\small{#1}}
\newcommand{\resumeSubheading}[4]{\item \textbf{#1} \hfill #2 \\ \textit{#3} \hfill \textit{#4}}
\newcommand{\resumeProjectHeading}[2]{\item #1 \hfill #2}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in,label={}]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItemListEnd}{\end{itemize}}
\begin{document}
{\Huge\bfseries {{NAME}}} \\
\small {{PHONE}} | {{EMAIL}} | {{LINKEDIN}} | {{GITHUB}} {{EXTRA_LINKS}}
{{PROFESSIONAL_SUMMARY_SECTION}}
\section*{Experience}
\resumeSubHeadingListStart
{{EXPERIENCE_ENTRIES}}
\resumeSubHeadingListEnd
\section*{Projects}
\resumeSubHeadingListStart
{{PROJECT_ENTRIES}}
\resumeSubHeadingListEnd
\section*{Education}
\resumeSubHeadingListStart
{{EDUCATION_ENTRIES}}
\resumeSubHeadingListEnd
\section*{Skills}
{{SKILLS}} | {{LANGUAGES}}
{{CERTIFICATIONS_SECTION}}
{{ACHIEVEMENTS_SECTION}}
\end{document}
""".strip()


def _make_sample_png_bytes() -> bytes:
    from PIL import Image

    img = Image.new("RGB", (320, 420), (245, 248, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((48, 60), "JANE DOE", fontsize=20, color=(0.1, 0.25, 0.6))
    page.insert_text((48, 82), "Staff Engineer | jane@example.com", fontsize=10)
    page.insert_text((48, 120), "EXPERIENCE", fontsize=12)
    return doc.tobytes()


async def _register_user_with_groq(client) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"tpluser_{suffix}",
            "email": f"tpl_{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    sec = await client.put(
        "/api/v1/secrets/groq",
        headers=headers,
        json={"api_key": "gsk_test_custom_template_key_12345", "label": "Test Groq"},
    )
    assert sec.status_code == 200
    return headers


@pytest.mark.asyncio
async def test_generate_custom_template_from_text_crud_and_preview(client):
    headers = await _register_user_with_groq(client)
    other_headers = await _register_user_with_groq(client)

    sample_pdf = _make_sample_pdf_bytes()
    groq_json = json.dumps({
        "name": "Navy Modern Grid",
        "description": "Clean navy single-column layout with crisp dividers.",
        "tag": "Modern",
        "tags": ["Modern", "Single-Column", "ATS"],
        "latex_source": _VALID_LATEX,
    })

    with (
        patch.object(
            template_generator_agent,
            "invoke_groq_chat",
            new=AsyncMock(return_value=groq_json),
        ),
        patch.object(
            template_generator_agent,
            "compile_latex_to_pdf",
            new=AsyncMock(return_value=(True, sample_pdf, "")),
        ),
    ):
        res = await client.post(
            "/api/v1/templates/custom/generate",
            headers=headers,
            data={
                "pasted_text": "Jane Doe\nStaff Engineer\nExperience: Acme Corp 2022-2025",
                "name": "Navy Modern Grid",
                "style_notes": "Keep navy accents",
            },
        )

    assert res.status_code == 201, res.text
    created = res.json()
    tpl_key = created["key"]
    assert tpl_key.startswith("custom-")
    assert created["source"] == "custom"
    assert created["name"] == "Navy Modern Grid"
    assert created["compiled_ok"] is True
    assert created["has_pdf"] is True
    assert created["thumbnail_url"].startswith("data:image/webp;base64,")
    assert "\\documentclass" in created["latex_source"]

    # Catalog /api/v1/templates exposes custom templates for this user only
    cat_owner = await client.get("/api/v1/templates", headers=headers)
    assert cat_owner.status_code == 200
    assert any(item["key"] == tpl_key for item in cat_owner.json()["custom"])

    cat_other = await client.get("/api/v1/templates", headers=other_headers)
    assert cat_other.status_code == 200
    assert all(item["key"] != tpl_key for item in cat_other.json()["custom"])

    # Dedicated detail, thumbnail, and PDF preview endpoints
    detail_res = await client.get(f"/api/v1/templates/{tpl_key}", headers=headers)
    assert detail_res.status_code == 200
    assert "\\begin{document}" in detail_res.json()["latex_source"]

    thumb_res = await client.get(f"/api/v1/templates/custom/{tpl_key}/thumbnail", headers=headers)
    assert thumb_res.status_code == 200
    assert thumb_res.headers["content-type"] == "image/webp"

    pdf_res = await client.get(f"/api/v1/templates/custom/{tpl_key}/preview-pdf", headers=headers)
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content.startswith(b"%PDF-")

    # Cross-user isolation
    assert (await client.get(f"/api/v1/templates/custom/{tpl_key}", headers=other_headers)).status_code == 404
    assert (await client.delete(f"/api/v1/templates/custom/{tpl_key}", headers=other_headers)).status_code == 404

    # Update LaTeX & recompile
    with patch.object(
        template_generator_agent,
        "compile_latex_to_pdf",
        new=AsyncMock(return_value=(True, sample_pdf, "")),
    ):
        upd = await client.put(
            f"/api/v1/templates/custom/{tpl_key}",
            headers=headers,
            json={
                "name": "Navy Modern Updated",
                "latex_source": _VALID_LATEX.replace("Skills", "Technical Skills"),
                "recompile_preview": True,
            },
        )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Navy Modern Updated"
    assert "Technical Skills" in upd.json()["latex_source"]

    # Ephemeral staging & verifier eval check
    me = (await client.get("/api/v1/auth/me", headers=headers)).json()
    async with use_user_template(tpl_key, user_id=me["id"]) as temp_dir:
        staged_tex = read_loaded_template_tex(temp_dir)
        assert "Technical Skills" in staged_tex
    assert not temp_dir.exists()

    evals = compute_resume_evals(
        latex_source=template_generator_agent.render_sample_latex_from_template(_VALID_LATEX),
        job_description="Python FastAPI Staff Engineer",
        job_role="Staff Engineer",
        company="Stripe",
        template_key=tpl_key,
    )
    assert evals["editor_eval"]["can_open_in_editor"] is True

    # Delete custom template
    del_res = await client.delete(f"/api/v1/templates/custom/{tpl_key}", headers=headers)
    assert del_res.status_code == 204
    assert (await client.get(f"/api/v1/templates/custom/{tpl_key}", headers=headers)).status_code == 404


@pytest.mark.asyncio
async def test_generate_custom_template_from_screenshot_and_pdf_with_auto_repair(client):
    headers = await _register_user_with_groq(client)
    sample_pdf = _make_sample_pdf_bytes()
    broken_latex = _VALID_LATEX.replace("\\end{document}", "\\undefinedcmd\n\\end{document}")

    vision_payload = json.dumps({
        "name": "Screenshot Two-Col",
        "description": "Replicated from uploaded resume screenshot.",
        "tag": "Two-Column",
        "tags": ["Two-Column", "Screenshot"],
        "latex_source": broken_latex,
    })

    # 1. Screenshot upload triggers vision + auto-repair when first compile fails
    with (
        patch.object(
            template_generator_agent,
            "_invoke_groq_vision_chat",
            new=AsyncMock(return_value=(vision_payload, "meta-llama/llama-4-scout-17b-16e-instruct")),
        ) as vision_mock,
        patch.object(
            template_generator_agent,
            "invoke_groq_chat",
            new=AsyncMock(return_value=_VALID_LATEX),
        ) as repair_mock,
        patch.object(
            template_generator_agent,
            "compile_latex_to_pdf",
            new=AsyncMock(
                side_effect=[
                    (False, None, "pdflatex exit=1: Undefined control sequence \\undefinedcmd"),
                    (True, sample_pdf, ""),
                ]
            ),
        ),
    ):
        res_img = await client.post(
            "/api/v1/templates/custom/generate",
            headers=headers,
            files={"file": ("resume_online.png", _make_sample_png_bytes(), "image/png")},
            data={"style_notes": "Keep header centered"},
        )

    assert res_img.status_code == 201, res_img.text
    data_img = res_img.json()
    assert data_img["source_type"] == "screenshot"
    assert data_img["compiled_ok"] is True
    assert data_img["model_used"] == "meta-llama/llama-4-scout-17b-16e-instruct"
    assert "\\undefinedcmd" not in data_img["latex_source"]
    assert vision_mock.await_count == 1
    assert repair_mock.await_count == 1

    # 2. PDF upload extracts page-1 image + font hints and invokes vision
    with (
        patch.object(
            template_generator_agent,
            "_invoke_groq_vision_chat",
            new=AsyncMock(
                return_value=(
                    json.dumps({
                        "name": "PDF Imported Style",
                        "description": "Extracted from sample PDF.",
                        "tag": "Minimal",
                        "tags": ["Minimal"],
                        "latex_source": _VALID_LATEX,
                    }),
                    "meta-llama/llama-4-maverick-17b-128e-instruct",
                )
            ),
        ),
        patch.object(
            template_generator_agent,
            "compile_latex_to_pdf",
            new=AsyncMock(return_value=(True, sample_pdf, "")),
        ),
    ):
        res_pdf = await client.post(
            "/api/v1/templates/custom/generate",
            headers=headers,
            files={"file": ("sample_cv.pdf", sample_pdf, "application/pdf")},
        )

    assert res_pdf.status_code == 201, res_pdf.text
    assert res_pdf.json()["source_type"] == "pdf"
    assert res_pdf.json()["name"] == "PDF Imported Style"
