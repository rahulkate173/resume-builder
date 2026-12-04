"""backend/tests/test_profiles.py"""
import pytest

@pytest.mark.asyncio
async def test_get_profile_auto_creates(client, auth_headers):
    resp = await client.get("/api/v1/profiles/me", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert "user_id" in body
    assert isinstance(body.get("skills"), list)

@pytest.mark.asyncio
async def test_update_profile(client, auth_headers):
    resp = await client.put("/api/v1/profiles/me", headers=auth_headers, json={
        "full_name": "Test User",
        "email": "test@example.com",
        "skills": ["Python", "FastAPI", "Docker"],
        "languages": ["Python", "Go"],
        "experience": [
            {
                "company": "Acme Corp",
                "role": "Software Engineer",
                "duration": "2022–2024",
                "location": "Remote",
                "bullets": ["Built scalable APIs serving 1M users"]
            }
        ]
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["full_name"] == "Test User"
    assert "Python" in body["skills"]
    assert len(body["experience"]) == 1

@pytest.mark.asyncio
async def test_profile_unauthenticated(client):
    resp = await client.get("/api/v1/profiles/me")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_profile_saves_social_usernames(client, auth_headers):
    resp = await client.put("/api/v1/profiles/me", headers=auth_headers, json={
        "github_username": "octocat",
        "linkedin_username": "jane-doe",
    })
    assert resp.status_code == 200
    assert resp.json()["github_username"] == "octocat"
    assert resp.json()["linkedin_username"] == "jane-doe"


@pytest.mark.asyncio
async def test_github_repositories_require_authentication(client):
    resp = await client.post("/api/v1/profiles/github/repos", json={"github_username": "octocat"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_github_repositories_reject_invalid_username(client, auth_headers):
    resp = await client.post(
        "/api/v1/profiles/github/repos",
        headers=auth_headers,
        json={"github_username": "not/a/username"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_github_repositories_return_public_project_data(client, auth_headers, monkeypatch):
    class MockResponse:
        status_code = 200
        headers = {}

        def json(self):
            return [{
                "name": "sample-project",
                "description": "A sample project",
                "html_url": "https://github.com/octocat/sample-project",
                "language": "Python",
                "topics": ["fastapi"],
                "stargazers_count": 12,
                "fork": False,
            }]

    class MockClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, params):
            assert url == "https://api.github.com/users/octocat/repos"
            assert params["per_page"] == 100
            return MockResponse()

    monkeypatch.setattr("app.routers.profiles.httpx.AsyncClient", MockClient)
    resp = await client.post(
        "/api/v1/profiles/github/repos",
        headers=auth_headers,
        json={"github_username": "octocat"},
    )
    assert resp.status_code == 200
    assert resp.json()["repositories"][0]["name"] == "sample-project"
    assert resp.json()["repositories"][0]["topics"] == ["fastapi"]


@pytest.mark.asyncio
async def test_parse_resume_apply_updates_profile_and_leaves_missing_fields_blank(
    client, auth_headers
):
    # Real PyMuPDF PDF generation + deterministic parsing (zero AI calls!)
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "\n".join(
            [
                "Rahul Kate",
                "rahul@example.com | +91 9325484464 | Pune, India",
                "https://github.com/rahulkate173 | https://www.linkedin.com/in/rahulkate",
                "Technical Skills",
                "Skills: Python, FastAPI, Docker",
                "Languages: Python, TypeScript",
                "Experience",
                "Acme Corp | Software Engineer | Jan 2023 - Present",
                "- Built scalable backend microservices",
                "Projects",
                "Resume Builder | Python, React",
                "- Created deterministic PDF resume parser",
            ]
        ),
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume?apply=true",
        headers=auth_headers,
        files={"file": ("old_resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] is True
    assert body["parser"] == "deterministic"
    assert body["parsed"]["full_name"] == "Rahul Kate"
    assert body["parsed"]["email"] == "rahul@example.com"
    assert body["parsed"]["github_username"] == "rahulkate173"
    assert body["parsed"]["linkedin_username"] == "rahulkate"
    assert "Python" in body["parsed"]["skills"]
    assert "TypeScript" in body["parsed"]["languages"]
    assert len(body["parsed"]["experience"]) == 1
    assert len(body["parsed"]["projects"]) == 1
    assert body["parsed"]["leetcode"] == ""
    assert body["parsed"]["certifications"] == []
    assert "LeetCode" in body["blank_fields"]
    assert "Certifications" in body["blank_fields"]

    # Confirm DB profile was directly updated
    me_resp = await client.get("/api/v1/profiles/me", headers=auth_headers)
    assert me_resp.status_code == 200
    me = me_resp.json()
    assert me["full_name"] == "Rahul Kate"
    assert me["github_username"] == "rahulkate173"
    assert "FastAPI" in me["skills"]
    assert me["leetcode"] == ""
    assert me["certifications"] == []

    # User can manually fill any blank fields afterward
    manual_resp = await client.put(
        "/api/v1/profiles/me",
        headers=auth_headers,
        json={"leetcode": "https://leetcode.com/u/rahulkate"},
    )
    assert manual_resp.status_code == 200
    assert manual_resp.json()["leetcode"] == "https://leetcode.com/u/rahulkate"
    assert manual_resp.json()["full_name"] == "Rahul Kate"


@pytest.mark.asyncio
async def test_parse_resume_extracts_pdf_hyperlink_annotations_without_ai(client, auth_headers):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "Jane Doe\njane@example.com | LinkedIn | GitHub | LeetCode\nEducation\nMIT B.S. Computer Science 2020 - 2024 GPA: 3.9/4.0\n",
    )
    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(140, 55, 190, 70), "uri": "https://www.linkedin.com/in/janedoe"})
    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(200, 55, 250, 70), "uri": "https://github.com/janedoe"})
    page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(260, 55, 320, 70), "uri": "https://leetcode.com/u/janedoe"})
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume",
        headers=auth_headers,
        files={"file": ("linked_resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    parsed = resp.json()["parsed"]
    assert parsed["linkedin"] == "https://www.linkedin.com/in/janedoe"
    assert parsed["linkedin_username"] == "janedoe"
    assert parsed["github"] == "https://github.com/janedoe"
    assert parsed["github_username"] == "janedoe"
    assert parsed["leetcode"] == "https://leetcode.com/u/janedoe"
    assert len(parsed["education"]) == 1
    assert parsed["education"][0]["gpa"] == "3.9/4.0"


@pytest.mark.asyncio
async def test_parse_resume_handles_two_column_pdf_and_letter_spaced_headings(client, auth_headers):
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    # Full-width header
    page.insert_textbox(
        fitz.Rect(36, 30, 560, 95),
        "Rahul Kate\nrahul@example.com | +91 9325484464 | Pune, India\nhttps://github.com/rahulkate173 | https://www.linkedin.com/in/rahulkate",
    )
    # Left column: Education + Skills
    page.insert_textbox(
        fitz.Rect(36, 120, 250, 420),
        "E D U C A T I O N\nPune Institute of Computer Technology\nB.E. in Computer Engineering\n08/2021 - 05/2025\nCGPA: 9.2/10\n",
    )
    page.insert_textbox(
        fitz.Rect(36, 430, 250, 650),
        "T E C H N I C A L   S K I L L S\nLanguages: Python, TypeScript\nFrameworks: FastAPI, React, Docker\n",
    )
    # Right column: Experience + Projects
    page.insert_textbox(
        fitz.Rect(290, 120, 560, 420),
        "1. Work Experience\nAcme Labs\nSoftware Engineer Intern | 06/2024 - 08/2024\n- Built REST APIs with FastAPI and MongoDB\n",
    )
    page.insert_textbox(
        fitz.Rect(290, 430, 560, 680),
        "2. Personal Projects\nAI Resume Builder | Python, React\n- Extracted structured profile data from PDFs\n",
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await client.post(
        "/api/v1/profiles/parse-resume",
        headers=auth_headers,
        files={"file": ("two_col_resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    parsed = resp.json()["parsed"]
    assert parsed["full_name"] == "Rahul Kate"
    assert len(parsed["education"]) == 1
    assert parsed["education"][0]["institution"] == "Pune Institute of Computer Technology"
    assert parsed["education"][0]["gpa"] == "9.2/10"
    assert len(parsed["experience"]) == 1
    assert parsed["experience"][0]["company"] == "Acme Labs"
    assert parsed["experience"][0]["role"] == "Software Engineer Intern"
    assert parsed["experience"][0]["duration"] == "06/2024 - 08/2024"
    assert len(parsed["projects"]) == 1
    assert parsed["projects"][0]["name"] == "AI Resume Builder"
    assert "FastAPI" in parsed["skills"]
    assert "Python" in parsed["languages"]
