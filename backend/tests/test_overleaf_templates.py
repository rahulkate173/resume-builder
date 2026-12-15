"""Tests for lazy-loaded Overleaf CV templates, ephemeral temp cleanup, and fast-fail errors."""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agents.jd_resume_pipeline import _deterministic_fill
from app.agents.verifier_agent import compute_resume_evals
from app.main import app
from app.services import latex_templates, template_loader


def test_templates_index_endpoints_read_metadata_only_and_respond_fast(tmp_path, monkeypatch):
    sample_index = [
        {
            "id": "executive",
            "key": "executive",
            "name": "Executive Monochrome",
            "label": "Executive",
            "category": "ATS",
            "tag": "ATS",
            "tags": ["ATS"],
            "description": "ATS single column.",
            "source": "built_in",
            "page": 0,
            "thumbnail_url": "",
            "source_url": "builtin://executive",
        },
        {
            "id": "ol-test123",
            "key": "ol-test123",
            "name": "Sample Overleaf CV",
            "label": "Sample Overleaf CV",
            "category": "Two-Column",
            "tag": "Top Pick",
            "tags": ["CV", "Two-Column"],
            "description": "Clean two-column CV template.",
            "source": "overleaf",
            "page": 1,
            "author": "Jane Author",
            "license": "CC BY 4.0",
            "top_pick": True,
            "documentclass": "article",
            "thumbnail_url": "/api/v1/templates/ol-test123/preview-image",
            "source_url": "https://www.overleaf.com/latex/templates/sample-overleaf-cv/test123",
            "pdf_url": "https://www.overleaf.com/latex/templates/sample-overleaf-cv/test123.pdf",
        },
    ]
    index_file = tmp_path / "templates_index.json"
    index_file.write_text(json.dumps(sample_index), encoding="utf-8")
    monkeypatch.setattr(template_loader, "TEMPLATES_INDEX_PATH", index_file)

    assert latex_templates.is_valid_template("ol-test123")
    assert latex_templates.is_overleaf_template("ol-test123")
    assert "ol-test123" not in latex_templates.get_template_names()
    assert "ol-test123" in latex_templates.get_all_template_names()

    client = TestClient(app)
    for endpoint in ("/api/templates", "/api/v1/templates"):
        t0 = time.perf_counter()
        res = client.get(endpoint, params={"q": "Sample Overleaf", "page": 1})
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert res.status_code == 200
        assert elapsed_ms < 250
        payload = res.json()
        assert payload["total"] == 1
        assert payload["overleaf"][0]["key"] == "ol-test123"
        assert "latex_source" not in payload["overleaf"][0]


def test_use_template_ephemeral_download_and_immediate_cleanup_on_success_and_error(tmp_path, monkeypatch):
    sample_index = [
        {
            "id": "ol-test123",
            "key": "ol-test123",
            "name": "Sample Overleaf CV",
            "label": "Sample Overleaf CV",
            "source": "overleaf",
            "page": 1,
            "documentclass": "article",
            "source_url": "https://www.overleaf.com/latex/templates/sample-overleaf-cv/test123",
        }
    ]
    index_file = tmp_path / "templates_index.json"
    index_file.write_text(json.dumps(sample_index), encoding="utf-8")
    monkeypatch.setattr(template_loader, "TEMPLATES_INDEX_PATH", index_file)

    html_body = (
        '<html><body><div id="modalViewSource"><pre><code>'
        "\\documentclass{article}\n\\begin{document}\nSample Jack Sparrow CV\n\\end{document}"
        "</code></pre></div></body></html>"
    )

    class _MockSyncClient:
        def __init__(self, *args, **kwargs):
            self.timeout = kwargs.get("timeout")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, *args, **kwargs):
            return httpx.Response(200, text=html_body, request=httpx.Request("GET", url))

    with patch("app.services.template_loader.httpx.Client", _MockSyncClient):
        with template_loader.use_template("ol-test123") as temp_dir:
            created_dir = temp_dir
            assert created_dir.exists()
            assert (created_dir / "main.tex").exists()
            assert "Sample Jack Sparrow CV" in template_loader.read_loaded_template_tex(created_dir)
            # Simulate intermediate build artifacts inside temp_dir
            (created_dir / "tailored.aux").write_text("aux", encoding="utf-8")
            (created_dir / "tailored.log").write_text("log", encoding="utf-8")
            (created_dir / "tailored.pdf").write_bytes(b"%PDF-1.4")

        # Deleted immediately after exiting `with`
        assert not created_dir.exists()

        # Also deleted immediately when an error is raised inside `with`
        captured_dir: list[Path] = []
        with pytest.raises(RuntimeError, match="forced compile error"):
            with template_loader.use_template("ol-test123") as temp_dir:
                captured_dir.append(temp_dir)
                assert temp_dir.exists()
                raise RuntimeError("forced compile error")
        assert len(captured_dir) == 1
        assert not captured_dir[0].exists()


@pytest.mark.asyncio
async def test_generate_endpoint_returns_400_and_502_json_without_hanging(client, tmp_path, monkeypatch):
    from app.core.security import get_current_user

    app.dependency_overrides[get_current_user] = lambda: {"sub": "user-123", "email": "u@example.com"}
    try:
        # 1. Unknown template -> clean 400 JSON immediately
        resp_400 = await client.post(
            "/api/v1/jd-resume/generate",
            json={
                "job_role": "Backend Engineer",
                "company": "Stripe",
                "job_description": "Build resilient Python APIs and distributed services.",
                "template_key": "ol-does-not-exist",
            },
        )
        assert resp_400.status_code == 400
        assert "not found" in resp_400.json()["detail"].lower()

        # 2. Download failure / timeout -> clean 502 JSON immediately
        sample_index = [
            {
                "id": "ol-broken502",
                "key": "ol-broken502",
                "name": "Broken Overleaf CV",
                "source": "overleaf",
                "source_url": "https://www.overleaf.com/latex/templates/broken/broken502",
            }
        ]
        index_file = tmp_path / "templates_index.json"
        index_file.write_text(json.dumps(sample_index), encoding="utf-8")
        monkeypatch.setattr(template_loader, "TEMPLATES_INDEX_PATH", index_file)

        class _TimeoutAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def get(self, url, *args, **kwargs):
                raise httpx.ReadTimeout("timed out")

        with patch("app.services.template_loader.httpx.AsyncClient", _TimeoutAsyncClient):
            resp_502 = await client.post(
                "/api/v1/jd-resume/generate",
                json={
                    "job_role": "Backend Engineer",
                    "company": "Stripe",
                    "job_description": "Build resilient Python APIs and distributed services.",
                    "template_key": "ol-broken502",
                },
            )
        assert resp_502.status_code == 502
        assert "timed out" in resp_502.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_minimal_academic_adaptation_and_evals():
    from app.services.pdf_service import validate_latex

    entries = template_loader.load_templates_index()
    assert len(entries) >= 326

    meta = template_loader.find_template_meta("ol-dztfsxjnjvhy")
    assert meta is not None
    raw_minimal_academic = r"""
\input{setup/packages.tex}
\begin{document}
\input{fields-cv/all.tex}
\end{document}
"""
    assert template_loader.is_self_contained_latex(raw_minimal_academic) is False
    adapted = template_loader._adapt_to_compilable_tex("ol-dztfsxjnjvhy", meta, raw_minimal_academic)
    assert template_loader.is_self_contained_latex(adapted) is True

    profile = {
        "full_name": "Ada Lovelace",
        "email": "ada@analytical.org",
        "skills": ["Python", "Mathematics"],
        "experience": [
            {
                "company": "Analytical Engine Lab",
                "role": "Lead Mathematician",
                "duration": "1842-1843",
                "bullets": ["Authored the first algorithm for machine execution."],
            }
        ],
    }
    filled = _deterministic_fill(adapted, profile, "Research Scientist", "Analytical Lab")
    valid, issues = validate_latex(filled)
    assert valid, issues
    assert "Ada Lovelace" in filled
    assert "{{" not in filled

    evals = compute_resume_evals(
        latex_source=filled,
        job_description="Looking for Python research mathematician.",
        job_role="Research Scientist",
        company="Analytical Lab",
        template_key="ol-dztfsxjnjvhy",
        profile=profile,
        pdf_success=True,
    )
    assert evals["editor_eval"]["checks"]["has_template_key"] is True
    assert evals["editor_eval"]["can_open_in_editor"] is True


def test_504_deadline_exceeded_is_transient_not_blocked():
    """504 DEADLINE_EXCEEDED must not match 'exceeded' in quota_markers and block the key."""
    from app.services.secrets_service import classify_gemini_error, is_transient_gemini_error

    err = RuntimeError("504 DEADLINE_EXCEEDED. {'error': {'code': 504, 'message': 'Deadline expired'}}")
    is_blocked, error_code, _ = classify_gemini_error(err)
    assert is_blocked is False
    assert error_code == "model_unavailable"
    assert is_transient_gemini_error(err) is True
