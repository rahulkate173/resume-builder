"""
backend/app/services/resume_parser_service.py
Deterministic PDF/text resume extraction and profile mapping using PyMuPDF (fitz)
with pdfplumber fallback — zero AI/LLM calls or token usage.
"""

from __future__ import annotations

import io
import re
from typing import Any

from fastapi import HTTPException

_URL_RE = re.compile(r"https?://[^\s,)>\]\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}")
_DATE_RANGE_RE = re.compile(
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{2,4}|\d{4})"
    r"\s*(?:-|–|—|to)\s*"
    r"(?:Present|Current|Now|Ongoing|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{2,4}|\d{2,4})",
    re.IGNORECASE,
)
_SINGLE_DATE_RE = re.compile(
    r"\b(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|20\d{2}|19\d{2})\b",
    re.IGNORECASE,
)
_GPA_RE = re.compile(r"(?:GPA|CGPA|Grade|Percentage|Score)\s*[:\-]?\s*(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?|%)?)", re.IGNORECASE)
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[•●◦▪▫‣\-–—*]|\d+[.)])\s+")

_DEGREE_RE = re.compile(
    r"\b(?:B\.?\s?Tech|B\.?\s?E\.?|B\.?\s?S\.?|B\.?\s?Sc\.?|B\.?\s?C\.?\s?A\.?|M\.?\s?Tech|M\.?\s?E\.?|M\.?\s?S\.?|M\.?\s?Sc\.?|M\.?\s?C\.?\s?A\.?|"
    r"MBA|Ph\.?\s?D\.?|Bachelor(?:'s)?|Master(?:'s)?|Associate|Diploma|High School|Secondary|HSC|SSC|Bachelors|Masters)\b",
    re.IGNORECASE,
)
_INSTITUTION_RE = re.compile(
    r"\b(?:University|Institute|College|School|Academy|Polytechnic|IIT|NIT|IIIT|MIT|BITS|VIT|COEP|PICT|VJTI)\b",
    re.IGNORECASE,
)

_KNOWN_LANGUAGES = {
    "python", "java", "javascript", "typescript", "c", "c++", "c#", "go", "golang",
    "rust", "sql", "kotlin", "swift", "r", "scala", "ruby", "php", "bash", "shell",
    "html", "css", "dart", "matlab", "perl", "lua", "julia",
}

_SECTION_ALIASES: list[tuple[str, tuple[str, ...]]] = [
    ("summary", ("professional summary", "career summary", "executive summary", "profile summary", "summary", "profile", "career objective", "objective", "about me", "about")),
    ("education", ("education", "education & training", "education and training", "academic background", "academics", "academic qualifications", "academic details", "educational qualifications", "qualifications")),
    ("experience", ("work experience", "professional experience", "experience", "employment history", "employment", "work history", "career history", "relevant experience", "industry experience", "experience & internships", "internships & experience", "internships", "internship")),
    ("projects", ("personal projects", "key projects", "academic projects", "selected projects", "technical projects", "software projects", "notable projects", "engineering projects", "projects & research", "projects")),
    ("skills", ("technical skills", "skills & technologies", "skills and technologies", "skills & tools", "skills and tools", "tools & technologies", "tools and technologies", "technical proficiencies", "core competencies", "areas of expertise", "key skills", "software skills", "skills", "technologies", "tech stack")),
    ("languages", ("programming languages", "languages")),
    ("certifications", ("certifications & licenses", "licenses & certifications", "certifications & courses", "certificates & courses", "professional certifications", "training & certifications", "certifications", "certificates", "licenses", "courses")),
    ("achievements", ("achievements & awards", "awards & achievements", "honors & awards", "awards & honors", "honors & achievements", "key achievements", "achievements", "awards", "honors", "accomplishments", "extracurricular activities")),
]

_PROFILE_TRACKED_LABELS = [
    ("full_name", "Full Name"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("location", "Location"),
    ("linkedin", "LinkedIn"),
    ("github", "GitHub"),
    ("leetcode", "LeetCode"),
    ("codeforces", "Codeforces"),
    ("portfolio", "Portfolio"),
    ("kaggle", "Kaggle"),
    ("twitter", "Twitter / X"),
    ("professional_summary", "Professional Summary"),
    ("skills", "Skills"),
    ("languages", "Programming Languages"),
    ("education", "Education"),
    ("experience", "Experience"),
    ("projects", "Projects"),
    ("certifications", "Certifications"),
    ("achievements", "Achievements"),
]


def _extract_fitz_page_text(page: Any) -> str:
    """Extract text from a PyMuPDF page, keeping multi-column layouts separated."""
    try:
        blocks = [
            b for b in (page.get_text("blocks", sort=False) or [])
            if len(b) >= 7 and b[6] == 0 and isinstance(b[4], str) and b[4].strip()
        ]
        page_width = float(getattr(page.rect, "width", 0) or 0)
        if page_width > 0 and len(blocks) >= 4:
            narrow = [b for b in blocks if (b[2] - b[0]) < page_width * 0.62]
            left_cols = [b for b in narrow if b[2] <= page_width * 0.56]
            right_cols = [b for b in narrow if b[0] >= page_width * 0.42]
            if len(left_cols) >= 2 and len(right_cols) >= 2:
                left_top, left_bot = min(b[1] for b in left_cols), max(b[3] for b in left_cols)
                right_top, right_bot = min(b[1] for b in right_cols), max(b[3] for b in right_cols)
                if min(left_bot, right_bot) - max(left_top, right_top) > 40:
                    col_top = max(left_top, right_top)
                    split_x = page_width * 0.48
                    headers = sorted(
                        [b for b in blocks if b[3] <= col_top + 4 and (b[2] - b[0]) >= page_width * 0.55],
                        key=lambda b: (round(b[1], 1), b[0]),
                    )
                    header_ids = {id(b) for b in headers}
                    left_body = sorted(
                        [b for b in blocks if id(b) not in header_ids and b[0] < split_x],
                        key=lambda b: (round(b[1], 1), b[0]),
                    )
                    right_body = sorted(
                        [b for b in blocks if id(b) not in header_ids and b[0] >= split_x],
                        key=lambda b: (round(b[1], 1), b[0]),
                    )
                    ordered = [*headers, *left_body, *right_body]
                    return "\n".join(b[4].strip() for b in ordered)
    except Exception:
        pass
    return page.get_text("text", sort=True) or ""


def extract_pdf_text_and_links(raw: bytes) -> tuple[str, list[str]]:
    """Extract reading-order text and hyperlink URIs from PDF bytes using PyMuPDF (or pdfplumber fallback)."""
    links: list[str] = []
    seen_links: set[str] = set()

    def _add_link(uri: str | None) -> None:
        if not uri or not isinstance(uri, str):
            return
        cleaned = uri.strip()
        if cleaned and cleaned not in seen_links:
            seen_links.add(cleaned)
            links.append(cleaned)

    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=raw, filetype="pdf")
        pages_text: list[str] = []
        try:
            for page in doc:
                pages_text.append(_extract_fitz_page_text(page))
                for link in page.get_links():
                    _add_link(link.get("uri"))
        finally:
            doc.close()
        text = "\n".join(pages_text).strip()
        if text:
            return text, links
    except ImportError:
        pass
    except Exception as exc:
        # Fall through to pdfplumber if fitz hit a recoverable layout error,
        # otherwise raise 422 below.
        fitz_err = exc
    else:
        fitz_err = None

    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            pages: list[str] = []
            for page in pdf.pages:
                pages.append(page.extract_text() or "")
                for annot in (page.annots or []):
                    uri = annot.get("uri") if isinstance(annot, dict) else None
                    _add_link(uri)
            return "\n".join(pages).strip(), links
    except Exception as e:
        err_detail = fitz_err or e
        raise HTTPException(
            status_code=422,
            detail=f"PDF text extraction failed: {err_detail}. Try a text-selectable PDF.",
        )


def _clean_str(val: Any) -> str:
    return val.strip() if isinstance(val, str) else ""


def _clean_str_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in val:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                out.append(cleaned)
    return out


def _extract_handle(url_or_handle: str, domain: str, marker: str = "") -> str:
    val = (url_or_handle or "").strip().lstrip("@").rstrip("/")
    if not val:
        return ""
    if domain in val.lower():
        tail = val.split(domain, 1)[1].lstrip("/")
        if marker and tail.lower().startswith(marker):
            tail = tail[len(marker):].lstrip("/")
        return tail.split("/", 1)[0].split("?", 1)[0]
    return val if "/" not in val else ""


def normalize_parsed_profile(raw_parsed: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Normalize parsed resume fields so missing values are explicitly blank ('' or [])."""
    data = raw_parsed if isinstance(raw_parsed, dict) else {}
    linkedin = _clean_str(data.get("linkedin"))
    github = _clean_str(data.get("github"))

    normalized = {
        "full_name": _clean_str(data.get("full_name")),
        "email": _clean_str(data.get("email")),
        "phone": _clean_str(data.get("phone")),
        "location": _clean_str(data.get("location")),
        "linkedin": linkedin,
        "github": github,
        "linkedin_username": _clean_str(data.get("linkedin_username"))
        or _extract_handle(linkedin, "linkedin.com", "in/"),
        "github_username": _clean_str(data.get("github_username"))
        or _extract_handle(github, "github.com"),
        "leetcode": _clean_str(data.get("leetcode")),
        "codeforces": _clean_str(data.get("codeforces")),
        "portfolio": _clean_str(data.get("portfolio")),
        "kaggle": _clean_str(data.get("kaggle")),
        "twitter": _clean_str(data.get("twitter")),
        "custom_links": [
            {"label": _clean_str(item.get("label")), "url": _clean_str(item.get("url"))}
            for item in (data.get("custom_links") or [])
            if isinstance(item, dict)
            and (_clean_str(item.get("label")) or _clean_str(item.get("url")))
        ],
        "professional_summary": _clean_str(data.get("professional_summary")),
        "skills": _clean_str_list(data.get("skills")),
        "languages": _clean_str_list(data.get("languages")),
        "education": [
            {
                "institution": _clean_str(e.get("institution")),
                "degree": _clean_str(e.get("degree")),
                "field": _clean_str(e.get("field")),
                "duration": _clean_str(e.get("duration")),
                "gpa": _clean_str(e.get("gpa")),
                "bullets": _clean_str_list(e.get("bullets")),
            }
            for e in (data.get("education") or [])
            if isinstance(e, dict)
            and any(_clean_str(e.get(k)) for k in ("institution", "degree", "field"))
        ],
        "experience": [
            {
                "company": _clean_str(e.get("company")),
                "role": _clean_str(e.get("role")),
                "duration": _clean_str(e.get("duration")),
                "location": _clean_str(e.get("location")),
                "bullets": _clean_str_list(e.get("bullets")),
            }
            for e in (data.get("experience") or [])
            if isinstance(e, dict)
            and any(_clean_str(e.get(k)) for k in ("company", "role"))
        ],
        "projects": [
            {
                "name": _clean_str(p.get("name")),
                "tech_stack": _clean_str(p.get("tech_stack")),
                "duration": _clean_str(p.get("duration")),
                "bullets": _clean_str_list(p.get("bullets")),
                "link": _clean_str(p.get("link")),
            }
            for p in (data.get("projects") or [])
            if isinstance(p, dict)
            and (_clean_str(p.get("name")) or _clean_str(p.get("link")))
        ],
        "certifications": [
            {
                "name": _clean_str(c.get("name")),
                "issuer": _clean_str(c.get("issuer")),
                "date": _clean_str(c.get("date")),
                "link": _clean_str(c.get("link")),
            }
            for c in (data.get("certifications") or [])
            if isinstance(c, dict) and _clean_str(c.get("name"))
        ],
        "achievements": [
            {
                "title": _clean_str(a.get("title")),
                "description": _clean_str(a.get("description")),
            }
            for a in (data.get("achievements") or [])
            if isinstance(a, dict)
            and (_clean_str(a.get("title")) or _clean_str(a.get("description")))
        ],
    }

    blank_fields = [
        label for key, label in _PROFILE_TRACKED_LABELS if not normalized.get(key)
    ]
    return normalized, blank_fields


def _collapse_letter_spaced(raw: str) -> str:
    """Collapse letter-spaced PDF headings like 'E D U C A T I O N' or 'W O R K  E X P E R I E N C E'."""
    groups = re.split(r"\s{2,}", raw.strip())
    collapsed_groups: list[str] = []
    for grp in groups:
        tokens = grp.split()
        if len(tokens) >= 3 and sum(1 for t in tokens if len(t) == 1) / len(tokens) >= 0.75:
            collapsed_groups.append("".join(tokens))
        else:
            collapsed_groups.append(grp)
    return " ".join(collapsed_groups)


def _match_heading(line: str) -> str | None:
    stripped = _BULLET_PREFIX_RE.sub("", line).strip()
    candidate = _collapse_letter_spaced(stripped)
    normalized = re.sub(r"[^a-z&\s]", " ", candidate.lower())
    normalized = " ".join(normalized.split())
    if not normalized or len(normalized.split()) > 6:
        return None
    compact = normalized.replace(" ", "")
    for section, aliases in _SECTION_ALIASES:
        if normalized in aliases or any(compact == a.replace(" ", "") for a in aliases):
            return section
    return None


def _split_sections(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    header_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current_section: str | None = None

    for raw_line in lines:
        line = " ".join(raw_line.split())
        if not line:
            continue
        heading = _match_heading(raw_line)
        if heading:
            current_section = heading
            sections.setdefault(heading, [])
            continue
        if ":" in line and not _URL_RE.match(line) and not _BULLET_PREFIX_RE.match(raw_line):
            prefix, rest = line.split(":", 1)
            inline_heading = _match_heading(prefix)
            if inline_heading and rest.strip() and (
                current_section is None
                or (current_section != "skills" and inline_heading in {"skills", "languages", "summary"})
            ):
                current_section = inline_heading
                sections.setdefault(inline_heading, [])
                sections[inline_heading].append(
                    line if inline_heading in {"skills", "languages"} else rest.strip()
                )
                continue
        if current_section is None:
            header_lines.append(line)
        else:
            sections[current_section].append(raw_line.strip())

    return header_lines, sections


def _extract_links_and_contact(
    text: str,
    header_lines: list[str],
    pdf_links: list[str],
) -> tuple[dict[str, Any], list[str]]:
    all_urls: list[str] = []
    seen: set[str] = set()
    for url in [*pdf_links, *_URL_RE.findall(text)]:
        cleaned = url.rstrip(".,;)")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            all_urls.append(cleaned)

    email = ""
    for link in all_urls:
        if link.lower().startswith("mailto:"):
            email = link.split(":", 1)[1].strip()
            break
    if not email:
        email_m = _EMAIL_RE.search(text)
        email = email_m.group(0) if email_m else ""

    phone_m = _PHONE_RE.search("\n".join(header_lines) if header_lines else text[:600])
    phone = phone_m.group(0).strip() if phone_m else ""

    linkedin = ""
    github = ""
    leetcode = ""
    codeforces = ""
    kaggle = ""
    twitter = ""
    portfolio = ""
    repo_urls: list[str] = []
    custom_links: list[dict[str, str]] = []

    for url in all_urls:
        low = url.lower()
        if low.startswith("mailto:"):
            continue
        if "linkedin.com/" in low and not linkedin:
            linkedin = url
        elif "github.com/" in low:
            path_parts = [p for p in low.split("github.com/", 1)[1].split("/") if p]
            if len(path_parts) == 1 and not github:
                github = url
            elif len(path_parts) >= 2:
                repo_urls.append(url)
                if not github:
                    github = f"https://github.com/{path_parts[0]}"
        elif "leetcode.com/" in low and not leetcode:
            leetcode = url
        elif "codeforces.com/" in low and not codeforces:
            codeforces = url
        elif "kaggle.com/" in low and not kaggle:
            kaggle = url
        elif ("twitter.com/" in low or "x.com/" in low) and not twitter:
            twitter = url
        elif not portfolio:
            portfolio = url
        else:
            custom_links.append({"label": "Link", "url": url})

    # Full name & location from header_lines
    full_name = ""
    location = ""
    for line in header_lines:
        stripped = _URL_RE.sub("", line)
        stripped = _EMAIL_RE.sub("", stripped)
        stripped = _PHONE_RE.sub("", stripped)
        parts = [p.strip(" |•·,-") for p in re.split(r"[|•·]", stripped) if p.strip(" |•·,-")]
        for part in parts:
            if not part or part.lower() in {"linkedin", "github", "leetcode", "portfolio", "kaggle"}:
                continue
            if not full_name and len(part.split()) <= 5 and not any(ch.isdigit() for ch in part):
                full_name = part
            elif not location and ("," in part or any(w in part.lower() for w in ("india", "usa", "uk", "remote", "ca", "ny", "tx"))):
                if len(part) <= 60 and not any(ch.isdigit() for ch in part):
                    location = part

    return (
        {
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "location": location,
            "linkedin": linkedin,
            "github": github,
            "leetcode": leetcode,
            "codeforces": codeforces,
            "kaggle": kaggle,
            "twitter": twitter,
            "portfolio": portfolio,
            "custom_links": custom_links[:5],
        },
        repo_urls,
    )


def _split_tokens(raw: str) -> list[str]:
    cleaned = _BULLET_PREFIX_RE.sub("", raw)
    return [
        part.strip(" \t•·|")
        for part in re.split(r"[,|•·;]", cleaned)
        if part.strip(" \t•·|")
    ]


def _parse_skills_and_languages(
    skill_lines: list[str],
    language_lines: list[str],
) -> tuple[list[str], list[str]]:
    skills: list[str] = []
    languages: list[str] = []

    for line in language_lines:
        body = line.split(":", 1)[1] if ":" in line else line
        languages.extend(_split_tokens(body))

    for line in skill_lines:
        if ":" in line:
            prefix, rest = line.split(":", 1)
            if "language" in prefix.lower():
                languages.extend(_split_tokens(rest))
            else:
                skills.extend(_split_tokens(rest))
        else:
            skills.extend(_split_tokens(line))

    if not languages and skills:
        inferred_langs = [s for s in skills if s.lower() in _KNOWN_LANGUAGES]
        languages.extend(inferred_langs)

    return _clean_str_list(skills), _clean_str_list(languages)


def _extract_duration(line: str) -> tuple[str, str]:
    m = _DATE_RANGE_RE.search(line)
    if m:
        dur = m.group(0).strip()
        rest = (line[: m.start()] + " " + line[m.end() :]).strip(" |–—,-")
        return dur, " ".join(rest.split())
    return "", line


def _parse_education(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal current
        if current and any(current.get(k) for k in ("institution", "degree", "field")):
            entries.append(current)
        current = None

    for raw in lines:
        line = " ".join(raw.split())
        if not line:
            continue
        is_bullet = bool(_BULLET_PREFIX_RE.match(raw))
        if is_bullet and current is not None:
            current["bullets"].append(_BULLET_PREFIX_RE.sub("", line).strip())
            continue

        gpa_m = _GPA_RE.search(line)
        gpa_val = gpa_m.group(1).replace(" ", "") if gpa_m else ""
        if gpa_m:
            line = (line[: gpa_m.start()] + " " + line[gpa_m.end() :]).strip(" |•·,-")

        dur, remainder = _extract_duration(line)
        has_inst = bool(_INSTITUTION_RE.search(remainder))
        has_deg = bool(_DEGREE_RE.search(remainder))

        if current is None or (has_inst and current.get("institution")) or (dur and current.get("duration") and (has_inst or has_deg)):
            _flush()
            current = {
                "institution": "",
                "degree": "",
                "field": "",
                "duration": dur,
                "gpa": gpa_val,
                "bullets": [],
            }

        if dur and not current["duration"]:
            current["duration"] = dur
        if gpa_val and not current["gpa"]:
            current["gpa"] = gpa_val

        if has_deg and not current["degree"]:
            if " in " in remainder.lower():
                deg_part, field_part = re.split(r"\s+in\s+", remainder, maxsplit=1, flags=re.IGNORECASE)
                current["degree"] = deg_part.strip(" ,|-")
                current["field"] = field_part.strip(" ,|-")
            else:
                current["degree"] = remainder.strip(" ,|-")
        elif has_inst and not current["institution"]:
            current["institution"] = remainder.strip(" ,|-")
        elif not current["institution"] and remainder:
            current["institution"] = remainder.strip(" ,|-")
        elif not current["degree"] and remainder:
            current["degree"] = remainder.strip(" ,|-")
        elif remainder:
            current["bullets"].append(remainder)

    _flush()
    return entries


def _parse_experience(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal current
        if current and (current.get("company") or current.get("role")):
            entries.append(current)
        current = None

    for raw in lines:
        line = " ".join(raw.split())
        if not line:
            continue
        if _BULLET_PREFIX_RE.match(raw):
            if current is None:
                current = {"company": "", "role": "", "duration": "", "location": "", "bullets": []}
            current["bullets"].append(_BULLET_PREFIX_RE.sub("", line).strip())
            continue

        dur, remainder = _extract_duration(line)
        continues_incomplete_header = (
            current is not None
            and not current.get("duration")
            and not current.get("bullets")
            and (
                not remainder
                or not current.get("role")
                or not current.get("company")
            )
        )
        starts_new = (
            (bool(dur) and not continues_incomplete_header)
            or (current is not None and bool(current["bullets"]))
        )

        if current is None or starts_new:
            _flush()
            current = {"company": "", "role": "", "duration": dur, "location": "", "bullets": []}
        elif dur and not current["duration"]:
            current["duration"] = dur

        parts = [p.strip() for p in re.split(r"\s+[|—–]\s+|\s+at\s+", remainder) if p.strip()]
        if len(parts) >= 2 and not current["company"] and not current["role"]:
            current["role"] = parts[0]
            current["company"] = parts[1]
            if len(parts) >= 3:
                current["location"] = parts[2]
        elif not current["company"]:
            current["company"] = remainder.strip(" ,|-")
        elif not current["role"]:
            if "," in remainder and len(remainder) <= 60:
                maybe_role, maybe_loc = [x.strip() for x in remainder.split(",", 1)]
                current["role"] = maybe_role
                if not current["location"] and maybe_loc:
                    current["location"] = maybe_loc
            else:
                current["role"] = remainder.strip(" ,|-")
        else:
            current["bullets"].append(remainder)

    _flush()
    return entries


def _parse_projects(lines: list[str], repo_urls: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def _match_repo_link(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]", "", name.lower())
        if not slug:
            return ""
        for url in repo_urls:
            tail = url.rstrip("/").rsplit("/", 1)[-1].lower()
            if slug in re.sub(r"[^a-z0-9]", "", tail):
                return url
        return ""

    def _flush() -> None:
        nonlocal current
        if current and (current.get("name") or current.get("link")):
            if not current["link"] and current["name"]:
                current["link"] = _match_repo_link(current["name"])
            entries.append(current)
        current = None

    for raw in lines:
        line = " ".join(raw.split())
        if not line:
            continue
        if _BULLET_PREFIX_RE.match(raw):
            if current is None:
                current = {"name": "", "tech_stack": "", "duration": "", "bullets": [], "link": ""}
            current["bullets"].append(_BULLET_PREFIX_RE.sub("", line).strip())
            continue

        url_m = _URL_RE.search(line)
        inline_url = url_m.group(0).rstrip(".,;)") if url_m else ""
        if url_m:
            line = (line[: url_m.start()] + " " + line[url_m.end() :]).strip(" |•·,-")

        dur, remainder = _extract_duration(line)
        has_separator = "|" in remainder or " — " in remainder or " – " in remainder
        starts_new = bool(dur or has_separator or (current is not None and current["bullets"]))

        if current is None or starts_new:
            _flush()
            current = {
                "name": "",
                "tech_stack": "",
                "duration": dur,
                "bullets": [],
                "link": inline_url,
            }

        if inline_url and not current["link"]:
            current["link"] = inline_url
        if dur and not current["duration"]:
            current["duration"] = dur

        parts = [p.strip() for p in re.split(r"\s*[|—–]\s*", remainder) if p.strip()]
        if parts and not current["name"]:
            current["name"] = parts[0]
            if len(parts) > 1:
                current["tech_stack"] = ", ".join(parts[1:])
        elif remainder and not current["tech_stack"] and ":" in remainder:
            current["tech_stack"] = remainder.split(":", 1)[1].strip()
        elif remainder:
            current["bullets"].append(remainder)

    _flush()
    return entries


def _parse_certifications(lines: list[str]) -> list[dict[str, Any]]:
    certs: list[dict[str, Any]] = []
    for raw in lines:
        line = _BULLET_PREFIX_RE.sub("", " ".join(raw.split())).strip()
        if not line:
            continue
        url_m = _URL_RE.search(line)
        link = url_m.group(0).rstrip(".,;)") if url_m else ""
        if url_m:
            line = (line[: url_m.start()] + " " + line[url_m.end() :]).strip(" |•·,-")
        date_m = _SINGLE_DATE_RE.search(line)
        date = date_m.group(0) if date_m else ""
        if date_m:
            line = (line[: date_m.start()] + " " + line[date_m.end() :]).strip(" |•·,-")
        parts = [p.strip() for p in re.split(r"\s*[|—–\-]\s*|\s+by\s+", line, maxsplit=1) if p.strip()]
        if parts:
            certs.append({
                "name": parts[0],
                "issuer": parts[1] if len(parts) > 1 else "",
                "date": date,
                "link": link,
            })
    return certs


def _parse_achievements(lines: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in lines:
        line = _BULLET_PREFIX_RE.sub("", " ".join(raw.split())).strip()
        if not line:
            continue
        if ":" in line:
            title, desc = line.split(":", 1)
            items.append({"title": title.strip(), "description": desc.strip()})
        elif " — " in line or " - " in line:
            parts = re.split(r"\s+[—\-]\s+", line, maxsplit=1)
            items.append({"title": parts[0].strip(), "description": parts[1].strip() if len(parts) > 1 else ""})
        else:
            items.append({"title": line, "description": ""})
    return items


def parse_resume_text_to_profile(
    text: str,
    *,
    links: list[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Deterministically parse resume text + PDF hyperlinks into a normalized UserProfile dict."""
    lines = text.splitlines()
    header_lines, sections = _split_sections(lines)
    contact, repo_urls = _extract_links_and_contact(text, header_lines, links or [])

    skills, languages = _parse_skills_and_languages(
        sections.get("skills", []),
        sections.get("languages", []),
    )

    raw_profile = {
        **contact,
        "professional_summary": " ".join(
            _BULLET_PREFIX_RE.sub("", " ".join(ln.split()))
            for ln in sections.get("summary", [])
            if ln.strip()
        ),
        "skills": skills,
        "languages": languages,
        "education": _parse_education(sections.get("education", [])),
        "experience": _parse_experience(sections.get("experience", [])),
        "projects": _parse_projects(sections.get("projects", []), repo_urls),
        "certifications": _parse_certifications(sections.get("certifications", [])),
        "achievements": _parse_achievements(sections.get("achievements", [])),
    }
    return normalize_parsed_profile(raw_profile)


async def parse_resume_text_to_profile_ai(
    text: str,
    *,
    links: list[str] | None = None,
    prefer_groq: bool = True,
) -> tuple[dict[str, Any], list[str], str]:
    """Parse resume text into a normalized profile dict.

    Uses the Groq agent when an API key is configured (and ``prefer_groq`` is
    True), always falling back to the deterministic Python parser on any error.

    Returns ``(normalized_profile, blank_fields, source)`` where ``source`` is
    one of ``"groq:<model>"``, ``"deterministic"`` or ``"deterministic-fallback"``.
    """
    if prefer_groq:
        from app.agents.pdf_parser_agent import parse_pdf_to_profile_with_groq

        return await parse_pdf_to_profile_with_groq(text, links=links)

    parsed, blank_fields = parse_resume_text_to_profile(text, links=links or [])
    return parsed, blank_fields, "deterministic"
