"""Regression tests for ATS-friendly JD resume formatting."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import jd_resume_pipeline
from app.agents.jd_resume_pipeline import (
    _apply_generated_bullets,
    _deterministic_fill,
    _extract_essential_profile,
    _github_repo_agent,
    _persist_jd_resume,
    _profile_with_github_projects,
)
from app.routers.jd_resume import JDResumeRequest
from app.services.latex_templates import get_template, get_template_names


def test_jd_resume_defaults_to_single_column_ats_template():
    request = JDResumeRequest(
        job_role="Software Engineer",
        company="Example",
        job_description="Build reliable software systems.",
    )

    assert request.template_key == "executive"


def test_resume_profile_keeps_projects_and_limits_page_content():
    profile = {
        "projects": [{"name": "Resume Builder", "bullets": ["Built it"]}],
        "experience": [
            {"company": "Example", "bullets": ["Delivered feature"]},
        ],
        "skills": [f"Skill {index}" for index in range(20)],
    }

    essential = _extract_essential_profile(profile)

    assert essential["projects"] == profile["projects"]
    assert len(essential["skills"]) == 16


def test_deterministic_jd_resume_formats_entries_as_ats_bullets():
    profile = {
        "full_name": "Jane Doe",
        "education": [{
            "institution": "Example University",
            "degree": "B.S.",
            "field": "Computer Science",
            "duration": "2022-2026",
        }],
        "experience": [{
            "company": "Example Co.",
            "role": "Engineer",
            "duration": "2024-Present",
            "bullets": ["Built a reliable service"],
        }],
        "projects": [{
            "name": "Resume Builder",
            "tech_stack": "Python, FastAPI",
            "bullets": ["Created an ATS-friendly resume tool"],
        }],
        "skills": ["Python", "FastAPI"],
    }

    latex = _deterministic_fill(
        get_template("executive"),
        profile,
        "Software Engineer",
        "Example",
    )

    assert "{{" not in latex
    assert "\\resumeSubheading{Example Co.}{2024-Present}{Engineer}" in latex
    assert "\\resumeItemListStart\n  \\resumeItem{Built a reliable service}\n\\resumeItemListEnd" in latex
    assert "\\resumeProjectHeading{\\textbf{Resume Builder} $|$ \\emph{Python, FastAPI}}" in latex
    assert "Created an ATS-friendly resume tool" in latex


@pytest.mark.parametrize("template_key", get_template_names())
def test_all_jd_templates_preserve_layout_and_render_profile_fields(template_key):
    profile = {
        "full_name": "Jane Doe",
        "email": "jane@example.com",
        "professional_summary": "Backend engineer with API experience.",
        "education": [{"institution": "Example University", "degree": "B.S.", "field": "CS"}],
        "experience": [{"company": "Example Co.", "role": "Engineer", "bullets": ["Built APIs"]}],
        "projects": [{"name": "Resume Builder", "tech_stack": "Python", "bullets": ["Built a tool"]}],
        "certifications": [{"name": "Cloud Certificate", "issuer": "Example"}],
        "achievements": [{"title": "Hackathon winner", "description": "First place"}],
        "skills": ["Python"],
        "languages": ["English"],
        "portfolio": "https://example.com",
        "custom_links": [{"label": "Blog", "url": "https://example.com/blog"}],
    }

    latex = _deterministic_fill(
        get_template(template_key),
        profile,
        "Software Engineer",
        "Example",
    )

    assert "{{" not in latex
    assert r"\newcommand{\resumeSubheading}" in latex
    assert r"\newcommand{\resumeProjectHeading}" in latex
    assert "Backend engineer with API experience." in latex
    assert "Cloud Certificate" in latex
    assert "Hackathon winner" in latex
    assert r"\href{https://example.com/blog}{Blog}" in latex


def test_empty_profile_does_not_invent_a_candidate_name():
    latex = _deterministic_fill(get_template("executive"), {}, "Engineer", "Example")

    assert "Your Name" not in latex
    assert "{{" not in latex


def test_generated_bullets_keep_profile_facts_and_ignore_mismatched_lists():
    profile = {
        "experience": [{"company": "Example Co.", "bullets": ["Built an API"]}],
        "projects": [{"name": "Tool", "bullets": ["Created a dashboard"]}],
    }

    tailored = _apply_generated_bullets(
        profile,
        {
            "experience_bullets": [["Developed a role-relevant API"]],
            "project_bullets": [["Created a dashboard"], ["Invented project"]],
        },
    )

    assert tailored["experience"][0]["company"] == "Example Co."
    assert tailored["experience"][0]["bullets"] == ["Developed a role-relevant API"]
    assert tailored["projects"] == profile["projects"]


def test_github_repo_projects_fill_only_available_resume_slots():
    profile = {"projects": [{"name": "Existing", "link": "https://example.com"}]}

    updated = _profile_with_github_projects(
        profile,
        [{
            "name": "github-project",
            "description": "A useful tool",
            "language": "Python",
            "topics": ["automation"],
            "url": "https://github.com/user/repo",
        }],
    )

    assert [project["name"] for project in updated["projects"]] == [
        "Existing",
        "github-project",
    ]
    assert updated["projects"][1]["bullets"] == ["A useful tool"]


@pytest.mark.asyncio
async def test_github_repo_fetch_reports_missing_username():
    repos, status, message = await _github_repo_agent("", "Python backend role")

    assert repos == []
    assert status == "skipped"
    assert "username" in message


@pytest.mark.asyncio
async def test_github_repo_fetch_reports_success_and_http_failure(monkeypatch):
    class Response:
        def __init__(self, status_code):
            self.status_code = status_code

        def json(self):
            return [{
                "name": "api-service",
                "description": "Python API service",
                "language": "Python",
                "topics": ["fastapi"],
                "html_url": "https://github.com/user/api-service",
            }]

    class Client:
        status_code = 200

        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            return Response(self.status_code)

    monkeypatch.setattr(jd_resume_pipeline.httpx, "AsyncClient", Client)

    repos, status, error = await _github_repo_agent("octocat", "Python API")
    assert status == "completed"
    assert error == ""
    assert repos[0]["name"] == "api-service"

    Client.status_code = 403
    repos, status, error = await _github_repo_agent("octocat", "Python API")
    assert repos == []
    assert status == "failed"
    assert "403" in error


@pytest.mark.asyncio
async def test_resume_generation_uses_selected_template_and_keeps_layout(monkeypatch):
    monkeypatch.setattr(
        jd_resume_pipeline,
        "settings",
        SimpleNamespace(has_gemini=True),
    )
    monkeypatch.setattr(
        jd_resume_pipeline,
        "invoke_chat",
        AsyncMock(return_value='{"experience_bullets":[["Built APIs"]],"project_bullets":[]}'),
    )

    latex = await jd_resume_pipeline._resume_generate_agent(
        job_role="Software Engineer",
        company="Example",
        summary="Python API role",
        profile={
            "full_name": "Jane Doe",
            "experience": [{
                "company": "Example Co.",
                "role": "Engineer",
                "bullets": ["Created services"],
            }],
            "projects": [],
        },
        github_repos=[],
        template_latex=get_template("modern"),
    )

    assert r"\documentclass[10pt,letterpaper]{article}" in latex
    assert r"\resumeSubheading{Example Co.}{}" in latex
    assert "Built APIs" in latex
    assert "{{" not in latex


@pytest.mark.asyncio
async def test_resume_persistence_failure_is_not_hidden(monkeypatch):
    class BrokenResumes:
        async def insert_one(self, document):
            raise RuntimeError("database unavailable")

    class FakeDatabase:
        resumes = BrokenResumes()

    monkeypatch.setattr("app.core.database.get_db", lambda: FakeDatabase())

    with pytest.raises(RuntimeError, match="database unavailable"):
        await _persist_jd_resume({
            "user_id": "test-user",
            "job_role": "Engineer",
            "company": "Example",
            "job_description": "Build dependable systems.",
            "template_key": "executive",
            "latex_source": r"\documentclass{article}",
            "pdf_bytes": None,
            "review": {"passed": True, "score": 90},
            "iterations": 1,
            "github_repos": [],
            "summary": "Example summary",
        })


def test_executive_template_avoids_negative_vspace_overlaps():
    tpl = get_template("executive")
    assert r"\vspace{-7pt}" not in tpl
    assert r"\vspace{-5pt}" not in tpl
    assert r"p{0.73\textwidth}" in tpl
    assert r"p{0.78\textwidth}" in tpl
