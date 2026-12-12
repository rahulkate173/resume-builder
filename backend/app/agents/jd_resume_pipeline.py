"""
backend/app/agents/jd_resume_pipeline.py

AI Resume Builder Multi-Agent Pipeline (LangGraph + LangSmith)
==============================================================
Implements the full multi-agent orchestration architecture:
  1. Profile + Selected Repos -> Groq distiller worker -> per-user SuperMemory
  2. Context inputs to Gemini (Main Model):
     - User profile (chosen projects, work experience, skills, links)
     - Selected LaTeX style template
     - Skills.md (specific resume.md agent specification)
     - JD & Title (company name, optional URL, JD) -> Tavily Search
     - SuperMemory (per-user compressed repository memories, Top-8 -> Top-4 rerank)
  3. Gemini <-> Human in the LOOP:
     - User reviews chosen projects, work experience, skills, and edit options
     - Loops with human feedback and new prompt for building resume in LaTeX
  4. Gemini -> LaTeX Resume -> Verifier Agent (same Groq model acting as agent
     invoking `@veriworkly/ats-engine-mcp` + structural/content/PDF checks)
  5. Verifier routing:
     - Passed -> final LaTeX resume + compiled PDF + MongoDB persistence
     - Failed -> routes back to Human in the LOOP to verify content and retry
       with a new prompt (or auto-retries up to MAX_GEN_ITER in headless mode)
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from datetime import datetime, timezone
from textwrap import dedent
from typing import Any, AsyncGenerator, Optional, TypedDict
from urllib.parse import urlparse

import httpx
from langchain_tavily import TavilySearch
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.agents.llm import invoke_chat
from app.agents.verifier_agent import verify_resume_with_groq_agent
from app.core.config import get_settings
from app.core.langsmith import (
    build_langgraph_trace_config,
    configure_langsmith_env,
    get_current_langsmith_run_id,
    load_resume_skills_md,
    traceable,
)
from app.services.ats_mcp_service import (
    ATS_SCORE_THRESHOLD,
    SIMILARITY_SCORE_THRESHOLD,
    evaluate_resume_with_ats_mcp,
)
from app.services.github_mcp_service import fetch_github_repos
from app.services.github_oauth_service import (
    enrich_selected_github_repos_for_generation,
    get_github_oauth_status,
    get_selected_authorized_repos_for_jd,
    sanitize_repo_context_text,
)
from app.services.github_sync_service import sync_selected_repos_to_memory
from app.services.latex_templates import get_template, get_template_names
from app.services.pdf_service import compile_latex_to_pdf
from app.services.secrets_service import (
    GeminiKeyBlockedError,
    has_effective_gemini,
    is_transient_gemini_error,
    use_agent_name,
    use_user_gemini_context,
    use_user_supermemory_context,
)
from app.services.supermemory_service import search_relevant_repos

settings = get_settings()
_REAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient

REVIEW_THRESHOLD = ATS_SCORE_THRESHOLD  # ATS score > 80 and similarity > 75 -> pass
MAX_GEN_ITER = 5                        # max auto-regeneration loops in headless mode
MAX_AUTO_RETRIES_ON_HITL = 1            # auto-retries before escalating failure to HITL


# ── Streaming step & result models ────────────────────────────────────────────

class JDPipelineStep:
    def __init__(
        self,
        agent: str,
        message: str,
        percent: int,
        data: dict | None = None,
        status: str = "completed",
    ):
        self.agent = agent
        self.message = message
        self.percent = percent
        self.data = data or {}
        self.status = status
        self.ts = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "agent": self.agent,
            "message": self.message,
            "percent": self.percent,
            "data": self.data,
            "status": self.status,
            "ts": self.ts,
        }


class JDPipelineResult:
    def __init__(self):
        self.summary: str = ""
        self.github_repos: list[dict] = []
        self.final_latex: str = ""
        self.pdf_bytes: Optional[bytes] = None
        self.pdf_success: bool = False
        self.pdf_error: str = ""
        self.review_score: int = 0
        self.iterations: int = 0
        self.success: bool = False
        self.error: str = ""
        self.needs_human_review: bool = False
        self.hitl_payload: Optional[dict[str, Any]] = None
        self.thread_id: Optional[str] = None
        self.resume_id: Optional[str] = None
        self.langsmith_run_id: Optional[str] = None
        self.review: dict[str, Any] = {}


# ─────────────────────────────────────────────────────────────────────────────
# AGENT 1 — Web Search (Tavily) from JD & Title
# ─────────────────────────────────────────────────────────────────────────────

def _extract_company_domain(company_url: Optional[str]) -> str:
    if not company_url or not isinstance(company_url, str):
        return ""
    cleaned = company_url.strip()
    if not cleaned:
        return ""
    if not cleaned.lower().startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    return (parsed.hostname or "").strip().lower().removeprefix("www.")


@traceable(name="tavily_web_search", run_type="tool")
async def _web_search_agent(
    job_role: str,
    company: str,
    job_description: str,
    company_url: Optional[str] = None,
) -> str:
    """Search Tavily for specific company engineering/product context within a tight token budget."""
    _ = job_description
    cleaned_url = (company_url or "").strip() or None
    domain = _extract_company_domain(cleaned_url)
    fallback_ctx = (
        f"Company: {company} ({cleaned_url}). Role: {job_role}."
        if cleaned_url
        else f"Company: {company}. Role: {job_role}."
    )
    if not settings.has_tavily:
        return fallback_ctx

    try:
        tavily_kwargs: dict[str, Any] = {
            "max_results": 3,
            "topic": "general",
            "include_answer": True,
            "include_raw_content": False,
            "search_depth": "basic",
        }
        if domain:
            tavily_kwargs["include_domains"] = [domain]

        tavily_search = TavilySearch(**tavily_kwargs)
        query = (
            f"{company} {domain} {job_role} engineering tech stack core products"
            if domain
            else f"{company} {job_role} engineering tech stack core products"
        )
        data = tavily_search.invoke({"query": query})
        answer = " ".join(str(data.get("answer") or "").split())[:350]
        results = data.get("results") or []

        if domain and not answer and not results:
            general_search = TavilySearch(
                max_results=3,
                topic="general",
                include_answer=True,
                include_raw_content=False,
                search_depth="basic",
            )
            data = general_search.invoke(
                {"query": f"{company} {cleaned_url} {job_role} engineering tech stack core products"}
            )
            answer = " ".join(str(data.get("answer") or "").split())[:350]
            results = data.get("results") or []

        snippets = "\n".join(
            f"- {str(r.get('title') or '').strip()[:80]}: {' '.join(str(r.get('content') or '').split())[:160]}"
            for r in results[:2]
            if isinstance(r, dict)
        )
        parts = [p for p in (f"Company Summary: {answer}" if answer else "", snippets) if p]
        if parts:
            return "\n".join(parts)[:750]
    except Exception:
        pass

    return fallback_ctx


# ─────────────────────────────────────────────────────────────────────────────
# JD Signal Extraction (for SuperMemory search & Gemini context)
# ─────────────────────────────────────────────────────────────────────────────

_SUMMARY_SYSTEM = dedent("""\
Extract ONLY the specific signals needed to tailor a resume and rank SuperMemory repos.
Return exactly 3 compact lines (<= 65 words total, no preamble):
Skills: <top 8-12 comma-separated technical skills, languages, frameworks, tools>
Focus: <3-4 core engineering responsibilities/competencies, comma-separated>
Product: <company product/domain in <= 12 words>
""")

_BOILERPLATE_LINE_RE = re.compile(
    r"(?i)^\s*(equal opportunity|eeo\b|we are an equal|benefits\b|perks\b|compensation\b|salary range|pay range|accommodation|diversity\b|privacy notice|disclaimer)"
)


def _compact_jd_for_summary(job_description: str, max_chars: int = 1200) -> str:
    """Strip HR/legal boilerplate and whitespace so Summary uses minimal tokens."""
    kept: list[str] = []
    for raw_line in (job_description or "").splitlines():
        line = " ".join(raw_line.split())
        if not line or _BOILERPLATE_LINE_RE.match(line):
            continue
        kept.append(line)
    compact = "\n".join(kept)
    if not compact:
        compact = " ".join((job_description or "").split())
    return compact[:max_chars]


def _fallback_structured_summary(
    company: str,
    job_role: str,
    compact_jd: str,
) -> str:
    """Build a compact 3-line summary deterministically when LLM output is unavailable or truncated."""
    from app.agents.fallback import fallback_parse_jd

    jd = fallback_parse_jd(compact_jd)
    skills = jd.hard_skills[:10] or re.findall(r"\b[A-Za-z][A-Za-z0-9.+#/-]{1,20}\b", compact_jd)[:10]
    skills_str = ", ".join(skills) if skills else job_role
    focus_items = jd.core_competencies[:4] or [job_role]
    return (
        f"Skills: {skills_str}\n"
        f"Focus: {', '.join(focus_items)}\n"
        f"Product: {company} - {job_role}"
    )


def _is_valid_summary(text: str) -> bool:
    cleaned = (text or "").strip()
    if len(cleaned) < 35 or cleaned.endswith((",", ":", "-", ";")):
        return False
    low = cleaned.lower()
    if "skills:" in low and "focus:" not in low:
        return False
    return True


@traceable(name="jd_signal_extractor", run_type="chain")
async def _summary_agent(company_info: str, company: str, job_role: str, job_description: str) -> str:
    """Extract compact skills/focus/product signals for SuperMemory query and Gemini main model."""
    compact_jd = _compact_jd_for_summary(job_description, max_chars=1200)
    if not has_effective_gemini(settings):
        return _fallback_structured_summary(company, job_role, compact_jd)

    try:
        compact_intel = " ".join((company_info or "").split())[:300]
        user_msg = dedent(f"""\
Company: {company} | Role: {job_role}
Intel: {compact_intel}
JD:
{compact_jd}
""")
        with use_agent_name("jd_summary"):
            response = await invoke_chat(
                _SUMMARY_SYSTEM,
                user_msg,
                temperature=0.1,
                max_tokens=160,
            )
        if _is_valid_summary(response):
            return response.strip()
    except GeminiKeyBlockedError:
        raise
    except Exception:
        pass
    return _fallback_structured_summary(company, job_role, compact_jd)


# ─────────────────────────────────────────────────────────────────────────────
# Profile Extraction (respecting HITL chosen projects, experience & skills)
# ─────────────────────────────────────────────────────────────────────────────

def _prioritize_for_summary(items: list[str], summary: str, limit: int) -> list[str]:
    if not summary:
        return items[:limit]
    summary_low = summary.lower()
    matched = [item for item in items if isinstance(item, str) and item.lower() in summary_low]
    rest = [item for item in items if isinstance(item, str) and item.lower() not in summary_low]
    return (matched + rest)[:limit]


def _extract_essential_profile(profile: dict, summary: str = "") -> dict:
    """Keep the most relevant profile details within a one-page resume budget."""
    return {
        "full_name": profile.get("full_name", ""),
        "email": profile.get("email", ""),
        "phone": profile.get("phone", ""),
        "linkedin": profile.get("linkedin", ""),
        "github": profile.get("github", ""),
        "location": profile.get("location", ""),
        "portfolio": profile.get("portfolio", ""),
        "leetcode": profile.get("leetcode", ""),
        "codeforces": profile.get("codeforces", ""),
        "kaggle": profile.get("kaggle", ""),
        "twitter": profile.get("twitter", ""),
        "custom_links": profile.get("custom_links", [])[:5],
        "professional_summary": profile.get("professional_summary", ""),
        "education": profile.get("education", [])[:2],
        "skills": _prioritize_for_summary(profile.get("skills", []), summary, 16),
        "languages": _prioritize_for_summary(profile.get("languages", []), summary, 8),
        "experience": [
            {**entry, "bullets": entry.get("bullets", [])[:3]}
            for entry in profile.get("experience", [])[:3]
        ],
        "projects": [
            {**project, "bullets": project.get("bullets", [])[:2]}
            for project in profile.get("projects", [])[:2]
        ],
        "certifications": profile.get("certifications", [])[:4],
        "achievements": profile.get("achievements", [])[:4],
        "featured_posts": profile.get("featured_posts", [])[:3],
    }


def _extract_github_username(profile: dict) -> str:
    github_value = profile.get("github_username") or profile.get("github") or ""
    github_username = str(github_value).strip().rstrip("/")
    if "github.com/" in github_username:
        github_username = github_username.split("github.com/", 1)[1].split("/", 1)[0]
    return github_username.removeprefix("@")


def _parse_iso_datetime(raw: Any) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# GitHub Repo Fallback Agent + Top-8 -> Top-4 Reranker
# ─────────────────────────────────────────────────────────────────────────────

@traceable(name="github_repo_fallback", run_type="tool")
async def _github_repo_agent(
    github_username: str,
    summary: str,
    limit: int = 5,
) -> tuple[list[dict], str, str]:
    """
    Fetch top GitHub repos via GitHub MCP (`@modelcontextprotocol/server-github`)
    with unauthenticated retry & REST fallback, and rank by summary keyword overlap.
    """
    if not github_username:
        return [], "skipped", "No GitHub username is saved in the profile."

    use_mcp = httpx.AsyncClient is _REAL_HTTPX_ASYNC_CLIENT
    repos, status, error, _source = await fetch_github_repos(
        github_username,
        use_mcp=use_mcp,
        client_cls=httpx.AsyncClient,
    )
    if status != "completed":
        return [], status, error

    summary_words = set(re.findall(r"\w+", summary.lower()))
    scored = []
    for repo in repos:
        if not isinstance(repo, dict) or repo.get("fork"):
            continue
        desc = (repo.get("description") or "").lower()
        name = (repo.get("name") or "").lower()
        lang = (repo.get("language") or "").lower()
        topics = [topic.lower() for topic in (repo.get("topics") or []) if isinstance(topic, str)]
        text_words = set(re.findall(r"\w+", f"{name} {desc} {lang} {' '.join(topics)}"))
        overlap = len(summary_words & text_words)
        scored.append((overlap, repo))

    scored.sort(key=lambda item: (item[0], item[1].get("stargazers_count", 0)), reverse=True)
    return [
        {
            "name": repo.get("name", ""),
            "description": repo.get("description") or "",
            "language": repo.get("language") or "",
            "topics": repo.get("topics") or [],
            "stars": repo.get("stargazers_count", 0),
            "url": repo.get("html_url", ""),
            "relevance_score": overlap,
        }
        for overlap, repo in scored[:limit]
    ], "completed", ""


def rerank_repo_candidates(
    candidates: list[dict[str, Any]],
    jd_summary: str,
    *,
    top_k: int = 4,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """
    Re-rank up to 8 GitHub project candidates down to the Top-4 using a composite score:
      - Supermemory semantic similarity (0.45)
      - Exact JD skill / stack overlap (0.30)
      - Recency from `pushed_at` (0.15)
      - README presence & star signals (0.10)
    """
    if not candidates:
        return []

    ref_now = now or datetime.now(timezone.utc)
    jd_tokens = {
        tok
        for tok in re.findall(r"[a-z0-9][a-z0-9.+#/-]{1,24}", (jd_summary or "").lower())
        if tok not in {"skills", "focus", "product", "and", "the", "with", "for", "from", "into"}
    }

    scored: list[tuple[float, float, int, dict[str, Any]]] = []
    for repo in candidates:
        if not isinstance(repo, dict):
            continue

        semantic_score = max(0.0, min(1.0, float(repo.get("supermemory_score") or 0.0)))

        repo_text = " ".join(
            [
                str(repo.get("name") or ""),
                str(repo.get("primary_language") or repo.get("language") or ""),
                " ".join(str(x) for x in (repo.get("languages") or [])),
                " ".join(str(x) for x in (repo.get("skills") or [])),
                " ".join(str(x) for x in (repo.get("topics") or [])),
                str(repo.get("summary") or repo.get("context_summary") or repo.get("description") or ""),
            ]
        ).lower()
        repo_tokens = set(re.findall(r"[a-z0-9][a-z0-9.+#/-]{1,24}", repo_text))
        if jd_tokens:
            matches = len(jd_tokens & repo_tokens)
            overlap_score = min(1.0, matches / max(1, min(len(jd_tokens), 8)))
        else:
            overlap_score = 0.0

        pushed_dt = _parse_iso_datetime(repo.get("pushed_at"))
        if pushed_dt is None:
            recency_score = 0.15
        else:
            age_days = max(0.0, (ref_now - pushed_dt).total_seconds() / 86400.0)
            if age_days <= 30:
                recency_score = 1.0
            elif age_days <= 90:
                recency_score = 0.8
            elif age_days <= 180:
                recency_score = 0.6
            elif age_days <= 365:
                recency_score = 0.4
            else:
                recency_score = 0.2

        has_readme = bool(repo.get("has_readme", bool(repo.get("context_summary"))))
        stars = int(repo.get("stars", repo.get("stargazers_count", 0)) or 0)
        signal_score = (0.6 if has_readme else 0.0) + 0.4 * min(1.0, stars / 25.0)

        composite = round(
            0.45 * semantic_score
            + 0.30 * overlap_score
            + 0.15 * recency_score
            + 0.10 * signal_score,
            4,
        )
        enriched = {
            **repo,
            "composite_score": composite,
            "relevance_score": (
                int(round(composite * 100))
                if repo.get("relevance_score") is None
                else repo["relevance_score"]
            ),
        }
        scored.append((composite, semantic_score, stars, enriched))

    scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [item[3] for item in scored[:max(1, top_k)]]


# ─────────────────────────────────────────────────────────────────────────────
# Gemini — Main Model (Profile + LaTeX Style + Skills.md + Tavily + SuperMemory + HITL)
# ─────────────────────────────────────────────────────────────────────────────

_GEN_SYSTEM = dedent("""\
You are the main Resume Builder agent (Gemini). Follow the attached Skills.md specification
strictly to tailor existing resume bullet points to the target role.
Return ONLY a JSON object with exactly these fields:
{
  "experience_bullets": [["rewritten bullet"], []],
  "project_bullets": [["rewritten bullet"], []]
}

Rules:
1. Keep the number and order of experience and project entries exactly as provided.
2. Keep the number of bullets in each entry exactly the same as the source.
3. Use only facts already present in the corresponding source entry or SuperMemory repo summary.
   Do not add fabricated claims, metrics, skills, employers, dates, or technologies.
4. If a source entry has no bullets, return an empty array for it.
5. Honor any Human-in-the-Loop feedback or custom prompt while preserving truthfulness.
6. Do not generate raw LaTeX or change names, contact details, or education.
""")


def _resume_generate_profile(
    profile: dict,
    github_repos: list[dict],
    max_projects: int = 2,
) -> dict:
    return _profile_with_github_projects(profile, github_repos, max_projects=max_projects)


@traceable(name="gemini_main_resume_agent", run_type="chain")
async def _resume_generate_agent(
    job_role: str,
    company: str,
    summary: str,
    profile: dict,
    github_repos: list[dict],
    template_latex: str,
    feedback: str = "",
    max_projects: int = 2,
    *,
    skills_md: str = "",
    company_info: str = "",
    user_prompt: str = "",
    human_feedback: str = "",
    template_key: str = "executive",
) -> str:
    """
    Gemini Main Model: combines profile, latex style, Skills.md, Tavily company intel,
    SuperMemory repo summaries, and any Human-in-the-Loop feedback / new prompt to produce
    the tailored LaTeX resume.
    """
    profile = _profile_with_github_projects(profile, github_repos, max_projects=max_projects)
    if not has_effective_gemini(settings):
        return _deterministic_fill(template_latex, profile, job_role, company)

    effective_skills_md = (skills_md or load_resume_skills_md() or "").strip()
    system_prompt = (
        f"{_GEN_SYSTEM}\n\n## Agent Skills Specification (Skills.md / resume.md)\n{effective_skills_md[:2500]}"
        if effective_skills_md
        else _GEN_SYSTEM
    )

    profile_json = json.dumps(profile, indent=2, default=str)
    repos_json = json.dumps(github_repos, indent=2, default=str)

    extra_blocks: list[str] = []
    if company_info and company_info.strip():
        extra_blocks.append(f"## Company Intel (Tavily Search)\n{company_info.strip()[:800]}")
    if human_feedback and human_feedback.strip():
        extra_blocks.append(f"## Human-in-the-Loop Feedback\n{human_feedback.strip()[:1000]}")
    if user_prompt and user_prompt.strip():
        extra_blocks.append(
            f"## Custom Prompt for Building Resume in LaTeX\n{user_prompt.strip()[:1000]}"
        )
    if feedback and feedback.strip():
        extra_blocks.append(f"## Previous Verifier Feedback\n{feedback.strip()[:1000]}")
    extra_section = ("\n\n" + "\n\n".join(extra_blocks)) if extra_blocks else ""

    user_msg = dedent(f"""\
## Target Role: {job_role} @ {company}
## Selected LaTeX Style: {template_key}

## Role & Company Summary
{summary}

## Candidate Profile (JSON)
{profile_json}

## Relevant GitHub Projects from SuperMemory (JSON)
{repos_json}{extra_section}

Rewrite only the existing experience and project bullets. Return the required JSON.
""")
    try:
        with use_agent_name("jd_generate"):
            raw = await invoke_chat(
                system_prompt,
                user_msg,
                temperature=0.3,
                max_tokens=2048,
            )
    except GeminiKeyBlockedError:
        raise
    except Exception as exc:
        if is_transient_gemini_error(exc):
            return _deterministic_fill(template_latex, profile, job_role, company)
        raise
    try:
        generated = json.loads(_strip_fences(raw))
    except json.JSONDecodeError as exc:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            raise RuntimeError("Gemini returned invalid structured resume content.") from exc
        try:
            generated = json.loads(match.group())
        except json.JSONDecodeError as nested_exc:
            raise RuntimeError("Gemini returned invalid structured resume content.") from nested_exc
    if not isinstance(generated, dict):
        raise RuntimeError("Gemini returned invalid structured resume content.")

    tailored_profile = _apply_generated_bullets(profile, generated)
    return _deterministic_fill(template_latex, tailored_profile, job_role, company)


def _profile_with_github_projects(
    profile: dict,
    repos: list[dict],
    max_projects: int = 2,
) -> dict:
    projects = list(profile.get("projects", []))[:max_projects]
    existing_links = {
        project.get("link") for project in projects if project.get("link")
    }
    for repo in repos:
        if len(projects) >= max_projects:
            break
        if repo.get("url") and repo.get("url") in existing_links:
            continue
        topics = repo.get("topics") or []
        languages = repo.get("languages") or (
            [repo.get("language", "")] if repo.get("language") else []
        )
        tech_stack = ", ".join(
            dict.fromkeys([*languages, *topics])
        ).strip(", ")
        raw_bullet = repo.get("context_summary") or repo.get("description") or ""
        clean_bullet = sanitize_repo_context_text(raw_bullet, max_chars=280)
        projects.append({
            "name": repo.get("name", ""),
            "tech_stack": tech_stack,
            "duration": "",
            "bullets": [clean_bullet] if clean_bullet else [],
            "link": repo.get("url", ""),
        })
    return {**profile, "projects": projects}


def _apply_generated_bullets(profile: dict, generated: dict) -> dict:
    tailored = dict(profile)
    for section, key in (
        ("experience", "experience_bullets"),
        ("projects", "project_bullets"),
    ):
        source_entries = profile.get(section, [])
        generated_entries = generated.get(key)
        if not isinstance(generated_entries, list) or len(generated_entries) != len(source_entries):
            continue

        updated_entries = []
        for source, bullets in zip(source_entries, generated_entries):
            source_bullets = source.get("bullets", [])
            if (
                isinstance(bullets, list)
                and len(bullets) == len(source_bullets)
                and all(isinstance(bullet, str) and bullet.strip() for bullet in bullets)
            ):
                updated_entries.append({
                    **source,
                    "bullets": [bullet.strip() for bullet in bullets],
                })
            else:
                updated_entries.append(source)
        tailored[section] = updated_entries
    return tailored


# ─────────────────────────────────────────────────────────────────────────────
# Verifier Agent (Same Groq Model acting as Agent + invoking ATS MCP + other checks)
# ─────────────────────────────────────────────────────────────────────────────

async def _compile_and_review_agent(
    summary: str,
    latex_source: str,
    job_description: str = "",
    *,
    profile: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
) -> tuple[dict, bool, Optional[bytes], str]:
    """
    Verifier Agent ("ATS check with MCP and other checks"):
    Uses the Groq model acting as a tool-calling agent to invoke
    `@veriworkly/ats-engine-mcp` alongside LaTeX/PDF/content checks.
    """
    return await verify_resume_with_groq_agent(
        latex_source=latex_source,
        job_description=job_description,
        summary=summary,
        profile=profile,
        user_id=user_id,
        compile_fn=compile_latex_to_pdf,
        ats_eval_fn=evaluate_resume_with_ats_mcp,
    )


async def _review_agent(
    summary: str,
    latex_source: str,
    job_description: str = "",
    *,
    profile: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
) -> dict:
    """Evaluate generated resume via Groq Verifier Agent + ATS Engine MCP."""
    evaluation, _, _, _ = await _compile_and_review_agent(
        summary=summary,
        latex_source=latex_source,
        job_description=job_description,
        profile=profile,
        user_id=user_id,
    )
    return evaluation


# ─────────────────────────────────────────────────────────────────────────────
# LangGraph Orchestration Pipeline (New Architecture)
# ─────────────────────────────────────────────────────────────────────────────

class JDPipelineState(TypedDict, total=False):
    # Core JD & Title
    job_role: str
    company: str
    company_url: Optional[str]
    job_description: str

    # Profile & user
    profile: dict
    user_id: str
    essential_profile: dict
    github_username: str

    # Style & Skills.md
    requested_template_key: str
    template_key: str
    template_latex: str
    skills_md: str

    # Tavily + JD Summary
    verified_company_info: Optional[str]
    company_info: str
    summary: str

    # Projects / Work Experience / Skills (HITL selectable)
    selected_profile_projects: Optional[list[dict]]
    selected_github_repos: Optional[list[dict]]
    selected_experience: Optional[list[dict]]
    selected_skills: Optional[list[str]]
    selected_languages: Optional[list[str]]
    max_projects: int

    # SuperMemory / GitHub retrieval
    github_repos: list[dict]
    github_fetch_status: str
    github_fetch_error: str
    github_fetch_count: int
    github_fetch_source: str
    repo_distiller_stats: dict

    # Gemini <-> Human in the LOOP
    enable_hitl_interrupts: bool
    hitl_approved: bool
    hitl_stage: str
    hitl_rounds: int
    hitl_aborted: bool
    human_feedback: str
    user_prompt: str
    proposed_plan: dict
    hitl_payload: dict
    needs_human_review: bool

    # Generation & Verifier Agent
    latex_source: str
    generation_error: str
    feedback: str
    review: dict
    prev_similarity_score: int
    iterations: int
    max_auto_retries: int
    pdf_success: bool
    pdf_bytes: Optional[bytes]
    pdf_error: str

    # Persistence & Tracing
    resume_id: Optional[str]
    thread_id: Optional[str]
    langsmith_run_id: Optional[str]


async def _select_jd_template(state: JDPipelineState) -> dict:
    """Select the LaTeX style template and load `Skills.md` (`resume.md` for agent)."""
    template_key = state.get("requested_template_key") or "executive"
    if template_key not in get_template_names():
        template_key = "executive"
    skills_md = load_resume_skills_md()
    return {
        "template_key": template_key,
        "template_latex": get_template(template_key),
        "skills_md": skills_md,
        "iterations": state.get("iterations", 0),
        "hitl_rounds": state.get("hitl_rounds", 0),
        "feedback": state.get("feedback", ""),
        "langsmith_run_id": get_current_langsmith_run_id() or state.get("langsmith_run_id"),
    }


async def _search_company(state: JDPipelineState) -> dict:
    """Run Tavily Search from JD & Title (unless user verified company info in HITL)."""
    verified = state.get("verified_company_info")
    if isinstance(verified, str) and verified.strip():
        return {"company_info": verified.strip()}
    return {
        "company_info": await _web_search_agent(
            state["job_role"],
            state["company"],
            state["job_description"],
            company_url=state.get("company_url"),
        )
    }


async def _summarize_job(state: JDPipelineState) -> dict:
    return {
        "summary": await _summary_agent(
            state["company_info"],
            state["company"],
            state["job_role"],
            state["job_description"],
        )
    }


async def _extract_profile(state: JDPipelineState) -> dict:
    """Extract profile details and apply any HITL selections for projects, experience, and skills."""
    profile = dict(state["profile"] or {})
    max_projects = max(0, int(state.get("max_projects", 2)))
    if state.get("selected_profile_projects") is not None:
        profile["projects"] = list(state["selected_profile_projects"] or [])[:max_projects]
    if state.get("selected_experience") is not None:
        profile["experience"] = list(state["selected_experience"] or [])
    if state.get("selected_skills") is not None:
        profile["skills"] = list(state["selected_skills"] or [])
    if state.get("selected_languages") is not None:
        profile["languages"] = list(state["selected_languages"] or [])

    github_username = _extract_github_username(profile)
    essential = _extract_essential_profile(profile, state.get("summary", ""))
    if state.get("selected_profile_projects") is not None:
        essential["projects"] = [
            {**project, "bullets": project.get("bullets", [])[:2]}
            for project in (state["selected_profile_projects"] or [])[:max_projects]
        ]
    if state.get("selected_experience") is not None:
        essential["experience"] = [
            {**entry, "bullets": entry.get("bullets", [])[:3]}
            for entry in (state["selected_experience"] or [])
        ]
    if state.get("selected_skills") is not None:
        essential["skills"] = list(state["selected_skills"] or [])[:16]
    if state.get("selected_languages") is not None:
        essential["languages"] = list(state["selected_languages"] or [])[:8]

    return {
        "essential_profile": essential,
        "github_username": github_username,
    }


async def _load_cached_synced_repos(user_id: Optional[str]) -> list[dict[str, Any]]:
    if not user_id:
        return []
    try:
        from app.core.database import get_db

        db = get_db()
        profile_doc = await db.profiles.find_one({"user_id": user_id})
        raw = (profile_doc or {}).get("github_synced_repos") or []
        return [r for r in raw if isinstance(r, dict) and r.get("name")]
    except RuntimeError:
        return []


async def _find_relevant_repositories(state: JDPipelineState) -> dict:
    """
    Query per-user SuperMemory for Groq-distilled repository summaries (Top-8 -> Top-4 rerank),
    honoring HITL-selected GitHub repos when provided and falling back to MongoDB cache / GitHub API.
    """
    max_projects = max(0, int(state.get("max_projects", 2)))
    profile = state.get("profile") or {}
    profile_projects = (
        state["selected_profile_projects"]
        if state.get("selected_profile_projects") is not None
        else profile.get("projects", [])
    )
    existing_projects = len(list(profile_projects or [])[:max_projects])
    available_slots = max(0, max_projects - existing_projects)

    if state.get("selected_github_repos") is not None:
        chosen = list(state["selected_github_repos"] or [])[:available_slots]
        chosen, _ = await enrich_selected_github_repos_for_generation(
            state.get("user_id", ""),
            chosen,
        )
        return {
            "github_repos": chosen,
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(chosen),
            "github_fetch_source": "hitl_selected",
        }

    user_id = state.get("user_id")
    summary = state.get("summary", "")
    github_username = state.get("github_username") or _extract_github_username(profile)

    # 1) Supermemory semantic retrieval (Top-8 -> Top-4 re-rank)
    sm_candidates: list[dict[str, Any]] = []
    if user_id:
        async with use_user_supermemory_context(user_id):
            sm_candidates = await search_relevant_repos(user_id, summary, limit=8)

    if sm_candidates:
        top_4 = rerank_repo_candidates(sm_candidates[:8], summary, top_k=4)
        return {
            "github_repos": top_4,
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(sm_candidates),
            "github_fetch_source": "supermemory",
        }

    # 2) Fallback: MongoDB cached synced briefs
    cached_briefs = await _load_cached_synced_repos(user_id)
    if cached_briefs:
        top_4 = rerank_repo_candidates(cached_briefs[:8], summary, top_k=4)
        return {
            "github_repos": top_4,
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(cached_briefs),
            "github_fetch_source": "mongodb_cache",
        }

    # 3) Fallback: Direct GitHub API / MCP search + selected authorized repos
    repos, status, error = await _github_repo_agent(
        github_username,
        summary,
        limit=8,
    )
    authorized_repos: list[dict] = []
    oauth_warning = ""
    try:
        authorized_repos, _oauth_status, oauth_warning = await get_selected_authorized_repos_for_jd(
            user_id,
            summary=summary,
            limit=8,
        )
    except RuntimeError:
        authorized_repos = []

    merged: list[dict] = []
    seen_keys: set[str] = set()
    for repo in [*authorized_repos, *repos]:
        key = str(repo.get("url") or repo.get("full_name") or repo.get("name") or "").lower()
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(repo)

    if merged:
        top_4 = rerank_repo_candidates(merged[:8], summary, top_k=4)
        return {
            "github_repos": top_4,
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(merged),
            "github_fetch_source": "github_api",
        }

    return {
        "github_repos": [],
        "github_fetch_status": status,
        "github_fetch_error": oauth_warning or error,
        "github_fetch_count": 0,
        "github_fetch_source": "none",
    }


def _build_hitl_plan(state: JDPipelineState) -> dict[str, Any]:
    essential = state.get("essential_profile") or {}
    repos = state.get("github_repos") or []
    return {
        "chosen_profile_projects": list(essential.get("projects") or []),
        "chosen_github_repos": list(repos),
        "work_experience": list(essential.get("experience") or []),
        "skills": list(essential.get("skills") or []),
        "languages": list(essential.get("languages") or []),
        "template_key": state.get("template_key", "executive"),
        "available_templates": get_template_names(),
        "company_info": state.get("company_info", ""),
        "summary": state.get("summary", ""),
        "max_projects": int(state.get("max_projects", 2)),
    }


async def _gemini_main_node(state: JDPipelineState) -> dict:
    """
    Gemini - as main model:
    Receives profile, latex style, Skills.md, Tavily Search, SuperMemory, and any
    Human-in-the-Loop feedback/new prompt.
    If interactive HITL is enabled and user hasn't approved yet, prepares the HITL
    proposal for review; otherwise builds the LaTeX resume.
    """
    if state.get("enable_hitl_interrupts") and not state.get("hitl_approved", False):
        plan = _build_hitl_plan(state)
        return {
            "proposed_plan": plan,
            "hitl_stage": "pre_generation",
        }

    try:
        latex_source = await _resume_generate_agent(
            job_role=state["job_role"],
            company=state["company"],
            summary=state["summary"],
            profile=state["essential_profile"],
            github_repos=state["github_repos"],
            template_latex=state["template_latex"],
            feedback=state.get("feedback", ""),
            max_projects=max(0, int(state.get("max_projects", 2))),
            skills_md=state.get("skills_md", ""),
            company_info=state.get("company_info", ""),
            user_prompt=state.get("user_prompt", ""),
            human_feedback=state.get("human_feedback", ""),
            template_key=state.get("template_key", "executive"),
        )
        return {
            "latex_source": latex_source,
            "generation_error": "",
            "hitl_stage": "none",
        }
    except GeminiKeyBlockedError:
        raise
    except Exception as exc:
        if state.get("enable_hitl_interrupts"):
            return {
                "latex_source": state.get("latex_source") or "",
                "generation_error": str(exc),
                "feedback": f"Resume generation failed: {exc}",
                "hitl_stage": "verification_failed",
            }
        raise


def _route_after_gemini(state: JDPipelineState) -> str:
    if state.get("enable_hitl_interrupts") and (
        not state.get("hitl_approved", False) or bool(state.get("generation_error"))
    ):
        return "human_in_the_loop"
    return "verifier"


async def _human_in_the_loop_node(state: JDPipelineState) -> dict:
    """
    Human in the LOOP:
    Pauses the LangGraph via `interrupt(...)` so the user can review chosen projects,
    work experience, skills, and edit options, and provide feedback + a new prompt
    for building the resume in LaTeX (or recover from a failed generation/verification).
    """
    stage = state.get("hitl_stage") or "pre_generation"
    payload = {
        "stage": stage,
        "thread_id": state.get("thread_id", ""),
        "plan": state.get("proposed_plan") or _build_hitl_plan(state),
        "latex_source": state.get("latex_source", ""),
        "review": state.get("review") or {},
        "generation_error": state.get("generation_error", ""),
        "feedback": state.get("feedback", ""),
        "iterations": state.get("iterations", 0),
        "hitl_rounds": state.get("hitl_rounds", 0),
    }

    resume_data = interrupt(payload)
    if not isinstance(resume_data, dict):
        resume_data = {"approved": True}

    if resume_data.get("abort"):
        return {
            "hitl_aborted": True,
            "hitl_approved": True,
            "needs_human_review": True,
            "hitl_payload": payload,
            "hitl_rounds": state.get("hitl_rounds", 0) + 1,
        }

    updates: dict[str, Any] = {
        "hitl_aborted": False,
        "hitl_rounds": state.get("hitl_rounds", 0) + 1,
        "hitl_approved": bool(resume_data.get("approved", True)),
        "generation_error": "",
        "needs_human_review": False,
        "hitl_payload": {},
    }

    if "human_feedback" in resume_data:
        updates["human_feedback"] = str(resume_data.get("human_feedback") or "")
    if "user_prompt" in resume_data or "new_prompt" in resume_data:
        updates["user_prompt"] = str(
            resume_data.get("user_prompt") or resume_data.get("new_prompt") or ""
        )
    if "verified_company_info" in resume_data and resume_data["verified_company_info"] is not None:
        info = str(resume_data["verified_company_info"]).strip()
        updates["verified_company_info"] = info
        updates["company_info"] = info

    template_key = resume_data.get("template_key")
    if isinstance(template_key, str) and template_key in get_template_names():
        updates["template_key"] = template_key
        updates["template_latex"] = get_template(template_key)

    max_projects = int(resume_data.get("max_projects", state.get("max_projects", 2)))
    updates["max_projects"] = max(0, max_projects)

    essential = dict(state.get("essential_profile") or {})
    if "selected_profile_projects" in resume_data and resume_data["selected_profile_projects"] is not None:
        sel_proj = list(resume_data["selected_profile_projects"])[:updates["max_projects"]]
        updates["selected_profile_projects"] = sel_proj
        essential["projects"] = sel_proj
    if "selected_experience" in resume_data and resume_data["selected_experience"] is not None:
        sel_exp = list(resume_data["selected_experience"])
        updates["selected_experience"] = sel_exp
        essential["experience"] = sel_exp
    if "selected_skills" in resume_data and resume_data["selected_skills"] is not None:
        sel_skills = list(resume_data["selected_skills"])
        updates["selected_skills"] = sel_skills
        essential["skills"] = sel_skills
    if "selected_languages" in resume_data and resume_data["selected_languages"] is not None:
        sel_langs = list(resume_data["selected_languages"])
        updates["selected_languages"] = sel_langs
        essential["languages"] = sel_langs
    updates["essential_profile"] = essential

    if "selected_github_repos" in resume_data and resume_data["selected_github_repos"] is not None:
        slots = max(0, updates["max_projects"] - len(essential.get("projects", [])))
        chosen_gh = list(resume_data["selected_github_repos"])[:slots]
        chosen_gh, _ = await enrich_selected_github_repos_for_generation(
            state.get("user_id", ""),
            chosen_gh,
        )
        updates["selected_github_repos"] = chosen_gh
        updates["github_repos"] = chosen_gh

    if stage == "verification_failed":
        # Reset auto-retry counter for the next generation cycle after human verification
        updates["iterations"] = 0

    return updates


def _route_after_hitl(state: JDPipelineState) -> str:
    if state.get("hitl_aborted"):
        return "compile_pdf"
    return "generate"


async def _review_jd_resume(state: JDPipelineState) -> dict:
    """Verifier Agent node: same Groq model acts as agent invoking MCP + other checks."""
    prev_sim = (
        state.get("review", {}).get("similarity_score", -1)
        if isinstance(state.get("review"), dict)
        else -1
    )
    review, pdf_success, pdf_bytes, pdf_error = await _compile_and_review_agent(
        summary=state["summary"],
        latex_source=state["latex_source"],
        job_description=state.get("job_description", ""),
        profile=state.get("essential_profile"),
        user_id=state.get("user_id"),
    )
    iterations = state.get("iterations", 0) + 1
    passed = bool(review.get("passed"))
    return {
        "review": review,
        "prev_similarity_score": prev_sim,
        "iterations": iterations,
        "feedback": review.get("feedback", ""),
        "pdf_success": pdf_success,
        "pdf_bytes": pdf_bytes,
        "pdf_error": pdf_error,
        "needs_human_review": not passed,
        "hitl_stage": "none" if passed else "verification_failed",
    }


def _route_jd_review(state: JDPipelineState) -> str:
    review = state["review"]
    if review.get("passed"):
        return "compile_pdf"

    if state.get("enable_hitl_interrupts"):
        max_auto = int(state.get("max_auto_retries", MAX_AUTO_RETRIES_ON_HITL))
        if review.get("mode") == "structural" or state.get("iterations", 0) >= max_auto:
            return "human_in_the_loop"
        return "generate"

    if state["iterations"] >= MAX_GEN_ITER:
        return "compile_pdf"
    if (
        review.get("mode") == "fallback"
        and state["iterations"] >= 2
        and review.get("ats_score", 0) > ATS_SCORE_THRESHOLD
        and review.get("similarity_score", 0) <= state.get("prev_similarity_score", -1)
    ):
        return "compile_pdf"
    return "generate"


async def _compile_jd_pdf(state: JDPipelineState) -> dict:
    if state.get("pdf_success") and state.get("pdf_bytes"):
        return {
            "pdf_success": True,
            "pdf_bytes": state["pdf_bytes"],
            "pdf_error": "",
        }
    if not (state.get("latex_source") or "").strip():
        return {
            "pdf_success": False,
            "pdf_bytes": None,
            "pdf_error": state.get("generation_error") or "No LaTeX source generated.",
        }
    pdf_success, pdf_bytes, pdf_error = await compile_latex_to_pdf(state["latex_source"])
    return {
        "pdf_success": pdf_success,
        "pdf_bytes": pdf_bytes,
        "pdf_error": pdf_error,
    }


async def _persist_jd_resume(state: JDPipelineState) -> dict:
    from app.core.database import get_db

    db = get_db()
    review = state.get("review") or {}
    persisted_repos = [
        {
            "name": repo.get("name", ""),
            "full_name": repo.get("full_name", ""),
            "language": repo.get("language", ""),
            "stars": repo.get("stars", 0),
            "url": repo.get("url", ""),
            "private": bool(repo.get("private", False)),
            **(
                {"description": repo.get("description", "")}
                if not repo.get("private") and repo.get("description")
                else {}
            ),
        }
        for repo in state.get("github_repos", [])
        if isinstance(repo, dict)
    ]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    doc = {
        "user_id": state["user_id"],
        "title": f"{state['job_role']} @ {state['company']}",
        "job_role": state["job_role"],
        "company": state["company"],
        "job_description": state["job_description"][:2000],
        "template_key": state["template_key"],
        "latex_output": state.get("latex_source", ""),
        "pdf_base64": (
            base64.b64encode(state["pdf_bytes"]).decode()
            if state.get("pdf_bytes")
            else None
        ),
        "verified": review.get("passed", False),
        "verification_score": review.get("score", 0),
        "verification_notes": review.get("feedback", ""),
        "jd_match_score": review.get("similarity_score", review.get("score", 0)),
        "ats_score": review.get("ats_score", review.get("score", 0)),
        "agent1_iterations": state.get("iterations", 0),
        "pipeline_type": "jd_agentic_v3",
        "github_repos_used": persisted_repos,
        "github_fetch_status": state.get("github_fetch_status", "unknown"),
        "review_mode": review.get("mode", "unknown"),
        "groq_verifier_used": bool(review.get("groq_agent_used", False)),
        "mcp_invoked_by_groq": bool(review.get("mcp_invoked_by_groq", False)),
        "skills_md_used": bool(state.get("skills_md")),
        "hitl_rounds": state.get("hitl_rounds", 0),
        "langsmith_run_id": state.get("langsmith_run_id"),
        "summary_used": state.get("summary", ""),
        "created_at": now,
        "updated_at": now,
    }
    inserted = await db.resumes.insert_one(doc)
    return {"resume_id": str(inserted.inserted_id)}


async def _persist_node(state: JDPipelineState) -> dict:
    return await _persist_jd_resume(state)


_pipeline_checkpointer = MemorySaver()


def _build_jd_pipeline_graph(checkpointer: Any = None):
    workflow = StateGraph(JDPipelineState)
    workflow.add_node("select_template", _select_jd_template)
    workflow.add_node("web_search", _search_company)
    workflow.add_node("summary", _summarize_job)
    workflow.add_node("profile", _extract_profile)
    workflow.add_node("github", _find_relevant_repositories)
    workflow.add_node("generate", _gemini_main_node)
    workflow.add_node("human_in_the_loop", _human_in_the_loop_node)
    workflow.add_node("review", _review_jd_resume)
    workflow.add_node("compile_pdf", _compile_jd_pdf)
    workflow.add_node("persist", _persist_node)

    workflow.add_edge(START, "select_template")
    workflow.add_edge("select_template", "web_search")
    workflow.add_edge("web_search", "summary")
    workflow.add_edge("summary", "profile")
    workflow.add_edge("summary", "github")
    workflow.add_edge("profile", "generate")
    workflow.add_edge("github", "generate")
    workflow.add_conditional_edges(
        "generate",
        _route_after_gemini,
        {"human_in_the_loop": "human_in_the_loop", "verifier": "review"},
    )
    workflow.add_conditional_edges(
        "human_in_the_loop",
        _route_after_hitl,
        {"generate": "generate", "compile_pdf": "compile_pdf"},
    )
    workflow.add_conditional_edges(
        "review",
        _route_jd_review,
        {
            "generate": "generate",
            "human_in_the_loop": "human_in_the_loop",
            "compile_pdf": "compile_pdf",
        },
    )
    workflow.add_edge("compile_pdf", "persist")
    workflow.add_edge("persist", END)
    return workflow.compile(checkpointer=checkpointer or _pipeline_checkpointer)


_jd_pipeline_graph = _build_jd_pipeline_graph()


def _initial_jd_state(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    user_id: str,
    template_key: str,
    *,
    company_url: Optional[str] = None,
    verified_company_info: Optional[str] = None,
    selected_profile_projects: Optional[list[dict]] = None,
    selected_github_repos: Optional[list[dict]] = None,
    selected_experience: Optional[list[dict]] = None,
    selected_skills: Optional[list[str]] = None,
    selected_languages: Optional[list[str]] = None,
    max_projects: int = 2,
    human_feedback: str = "",
    user_prompt: str = "",
    enable_hitl_interrupts: bool = False,
    hitl_approved: Optional[bool] = None,
    max_auto_retries: int = MAX_AUTO_RETRIES_ON_HITL,
    thread_id: Optional[str] = None,
) -> JDPipelineState:
    resolved_thread = thread_id or str(uuid.uuid4())
    # If caller pre-supplied HITL selections (e.g. from /prepare) or HITL interrupts are off, start approved
    effective_approved = (
        hitl_approved
        if hitl_approved is not None
        else (not enable_hitl_interrupts)
    )
    return {
        "job_role": job_role,
        "company": company,
        "company_url": (company_url or "").strip() or None,
        "job_description": job_description,
        "profile": profile,
        "user_id": user_id,
        "requested_template_key": template_key,
        "verified_company_info": verified_company_info,
        "selected_profile_projects": selected_profile_projects,
        "selected_github_repos": selected_github_repos,
        "selected_experience": selected_experience,
        "selected_skills": selected_skills,
        "selected_languages": selected_languages,
        "max_projects": max(0, int(max_projects)),
        "human_feedback": human_feedback,
        "user_prompt": user_prompt,
        "enable_hitl_interrupts": enable_hitl_interrupts,
        "hitl_approved": effective_approved,
        "max_auto_retries": max(1, int(max_auto_retries)),
        "thread_id": resolved_thread,
    }


def _jd_result_from_state(state: dict[str, Any]) -> JDPipelineResult:
    result = JDPipelineResult()
    result.summary = state.get("summary", "")
    result.github_repos = state.get("github_repos", [])
    result.final_latex = state.get("latex_source", "")
    result.pdf_bytes = state.get("pdf_bytes")
    result.pdf_success = bool(state.get("pdf_success", False))
    result.pdf_error = state.get("pdf_error", "")
    review = state.get("review") or {}
    result.review = review
    result.review_score = review.get("score", 0)
    result.iterations = state.get("iterations", 0)
    result.needs_human_review = bool(state.get("needs_human_review", False))
    result.hitl_payload = state.get("hitl_payload")
    result.thread_id = state.get("thread_id")
    result.resume_id = state.get("resume_id")
    result.langsmith_run_id = state.get("langsmith_run_id")
    result.success = True
    return result


# ─────────────────────────────────────────────────────────────────────────────
# HITL Pre-flight Discovery (/prepare)
# ─────────────────────────────────────────────────────────────────────────────

@traceable(name="prepare_jd_hitl_preview", run_type="chain")
async def prepare_jd_hitl_preview(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    user_id: str,
    max_repos: int = 20,
    company_url: Optional[str] = None,
) -> dict:
    """Run company web search + SuperMemory/GitHub repo discovery + profile review payload for HITL."""
    configure_langsmith_env(settings)
    async with use_user_gemini_context(user_id):
        company_info = await _web_search_agent(
            job_role,
            company,
            job_description,
            company_url=company_url,
        )
        summary = await _summary_agent(company_info, company, job_role, job_description)

    github_username = _extract_github_username(profile)

    # Prefer SuperMemory repo memories if already distilled, merged with GitHub MCP/REST
    sm_repos: list[dict] = []
    if user_id:
        async with use_user_supermemory_context(user_id):
            sm_repos = await search_relevant_repos(user_id, summary, limit=max_repos)

    repos, gh_status, gh_error = await _github_repo_agent(
        github_username,
        summary,
        limit=max_repos,
    )

    oauth_connected = False
    oauth_status = "not_configured"
    oauth_login = ""
    oauth_warning = ""
    selected_count = 0
    authorized_repos: list[dict] = []
    try:
        oauth_info = await get_github_oauth_status(user_id)
        oauth_connected = oauth_info.connected
        oauth_status = oauth_info.status
        oauth_login = oauth_info.github_login
        selected_count = len(oauth_info.selected_repos)
        authorized_repos, auth_status, oauth_warning = await get_selected_authorized_repos_for_jd(
            user_id,
            summary=summary,
            limit=max_repos,
        )
        if auth_status in ("revoked", "insufficient_scope", "rate_limited"):
            oauth_status = auth_status
    except RuntimeError:
        pass

    merged_repos: list[dict] = []
    seen_keys: set[str] = set()
    for repo in [*sm_repos, *authorized_repos, *repos]:
        key = str(repo.get("url") or repo.get("full_name") or repo.get("name") or "").lower()
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        merged_repos.append(repo)

    effective_status = (
        "completed"
        if (sm_repos or authorized_repos) and gh_status != "completed"
        else gh_status
    )
    return {
        "company": company,
        "company_url": (company_url or "").strip(),
        "job_role": job_role,
        "company_info": company_info,
        "tavily_used": bool(settings.has_tavily),
        "summary": summary,
        "github_username": github_username,
        "github_fetch_status": effective_status,
        "github_fetch_error": gh_error,
        "github_repos": merged_repos,
        "github_oauth_connected": oauth_connected,
        "github_oauth_status": oauth_status,
        "github_oauth_login": oauth_login,
        "github_oauth_warning": oauth_warning,
        "github_selected_repos_count": selected_count,
        "profile_projects": list(profile.get("projects", [])),
        "profile_experience": list(profile.get("experience", [])),
        "profile_skills": list(profile.get("skills", [])),
        "profile_languages": list(profile.get("languages", [])),
        "default_max_projects": 2,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Public Execution & HITL Resume Entrypoints
# ─────────────────────────────────────────────────────────────────────────────

async def run_jd_pipeline(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    user_id: str,
    template_key: str = "executive",
    *,
    company_url: Optional[str] = None,
    verified_company_info: Optional[str] = None,
    selected_profile_projects: Optional[list[dict]] = None,
    selected_github_repos: Optional[list[dict]] = None,
    selected_experience: Optional[list[dict]] = None,
    selected_skills: Optional[list[str]] = None,
    selected_languages: Optional[list[str]] = None,
    max_projects: int = 2,
    human_feedback: str = "",
    user_prompt: str = "",
    enable_hitl_interrupts: bool = False,
    hitl_approved: Optional[bool] = None,
    max_auto_retries: int = MAX_AUTO_RETRIES_ON_HITL,
    thread_id: Optional[str] = None,
    sync_selected_to_supermemory: bool = False,
) -> JDPipelineResult:
    """Run the multi-agent JD resume LangGraph pipeline and return its result."""
    configure_langsmith_env(settings)
    if sync_selected_to_supermemory and selected_github_repos:
        try:
            await sync_selected_repos_to_memory(user_id, selected_github_repos)
        except Exception:
            pass

    initial = _initial_jd_state(
        job_role,
        company,
        job_description,
        profile,
        user_id,
        template_key,
        company_url=company_url,
        verified_company_info=verified_company_info,
        selected_profile_projects=selected_profile_projects,
        selected_github_repos=selected_github_repos,
        selected_experience=selected_experience,
        selected_skills=selected_skills,
        selected_languages=selected_languages,
        max_projects=max_projects,
        human_feedback=human_feedback,
        user_prompt=user_prompt,
        enable_hitl_interrupts=enable_hitl_interrupts,
        hitl_approved=hitl_approved,
        max_auto_retries=max_auto_retries,
        thread_id=thread_id,
    )
    trace_config = build_langgraph_trace_config(
        run_name="jd_resume_pipeline",
        user_id=user_id,
        thread_id=initial["thread_id"],
        tags=["jd_pipeline", template_key],
        metadata={"job_role": job_role, "company": company, "template_key": template_key},
    )

    async with use_user_gemini_context(user_id):
        state = await _jd_pipeline_graph.ainvoke(initial, config=trace_config)

    if "__interrupt__" in state and state["__interrupt__"]:
        interrupt_val = state["__interrupt__"][0]
        payload = getattr(interrupt_val, "value", interrupt_val)
        res = _jd_result_from_state(state)
        res.needs_human_review = True
        res.hitl_payload = payload if isinstance(payload, dict) else {"value": payload}
        return res

    return _jd_result_from_state(state)


async def resume_jd_pipeline(
    *,
    thread_id: str,
    user_id: str,
    resume_payload: dict[str, Any],
) -> JDPipelineResult:
    """Resume a paused HITL LangGraph thread with human feedback, edits, and/or new prompt."""
    configure_langsmith_env(settings)
    trace_config = build_langgraph_trace_config(
        run_name="jd_resume_pipeline_hitl_resume",
        user_id=user_id,
        thread_id=thread_id,
        tags=["jd_pipeline", "hitl_resume"],
        metadata={"thread_id": thread_id},
    )
    async with use_user_gemini_context(user_id):
        state = await _jd_pipeline_graph.ainvoke(
            Command(resume=resume_payload),
            config=trace_config,
        )

    if "__interrupt__" in state and state["__interrupt__"]:
        interrupt_val = state["__interrupt__"][0]
        payload = getattr(interrupt_val, "value", interrupt_val)
        res = _jd_result_from_state(state)
        res.needs_human_review = True
        res.hitl_payload = payload if isinstance(payload, dict) else {"value": payload}
        return res

    return _jd_result_from_state(state)


async def get_jd_pipeline_state(thread_id: str) -> Optional[dict[str, Any]]:
    """Inspect the saved LangGraph checkpoint state for a given `thread_id`."""
    snapshot = await _jd_pipeline_graph.aget_state(
        {"configurable": {"thread_id": thread_id}}
    )
    values = getattr(snapshot, "values", None)
    return dict(values) if isinstance(values, dict) else None


def _emit_node_step(
    node: str,
    values: dict[str, Any],
    state: dict[str, Any],
    *,
    company: str,
    gemini_active: bool,
) -> list[dict[str, Any]]:
    steps_out: list[dict[str, Any]] = []
    if node == "web_search":
        cleaned_url = (state.get("company_url") or "").strip()
        target_label = f"{company} ({cleaned_url})" if cleaned_url else company
        steps_out.append(
            JDPipelineStep(
                "web_search",
                (
                    f"⚠️ Web search skipped; using the job description for {target_label}."
                    if not settings.has_tavily
                    else f"🔍 Searching the web for {target_label}…"
                ),
                5,
                status="completed" if settings.has_tavily else "skipped",
            ).to_dict()
        )
    elif node == "summary":
        steps_out.append(
            JDPipelineStep(
                "summary",
                (
                    "⚠️ AI summary skipped; using a concise job-description fallback."
                    if not gemini_active
                    else "📝 Summarising company intel & JD…"
                ),
                20,
                status="completed" if gemini_active else "skipped",
            ).to_dict()
        )
        steps_out.append(
            JDPipelineStep(
                "github",
                "🔍 Searching synced GitHub memories via Supermemory and ranking top projects...",
                35,
                status="running",
            ).to_dict()
        )
    elif node == "profile":
        steps_out.append(
            JDPipelineStep(
                "profile",
                "👤 Extracting profile details & Skills.md context…",
                30,
                status="completed",
            ).to_dict()
        )
    elif node == "github":
        repos = values["github_repos"]
        fetch_status = values["github_fetch_status"]
        fetched_count = values["github_fetch_count"]
        fetch_source = values.get("github_fetch_source", "github_api")
        if fetch_status == "skipped":
            github_message = values["github_fetch_error"]
            github_status = "skipped"
        elif fetch_status == "failed":
            github_message = f"{values['github_fetch_error']} Continuing with saved profile."
            github_status = "failed"
        elif fetched_count == 0:
            github_message = "GitHub fetch succeeded; no repositories were found."
            github_status = "completed"
        elif not repos:
            github_message = (
                f"Fetched {fetched_count} repositories; the profile already has "
                "the available project slots."
            )
            github_status = "completed"
        elif fetch_source == "supermemory":
            github_message = (
                f"Retrieved {fetched_count} Supermemory repo memories and ranked top {len(repos)} projects."
            )
            github_status = "completed"
        elif fetch_source == "mongodb_cache":
            github_message = (
                f"Ranked top {len(repos)} projects from {fetched_count} synced MongoDB repo briefs."
            )
            github_status = "completed"
        else:
            github_message = (
                f"Fetched {fetched_count} repositories and selected {len(repos)} for the resume."
            )
            github_status = "completed"
        steps_out.append(
            JDPipelineStep(
                "github",
                github_message,
                45,
                {
                    "status": fetch_status,
                    "source": fetch_source,
                    "fetched": fetched_count,
                    "included": len(repos),
                    "repos": [repo["name"] for repo in repos],
                },
                status=github_status,
            ).to_dict()
        )
    elif node == "generate":
        if values.get("hitl_stage") == "pre_generation":
            steps_out.append(
                JDPipelineStep(
                    "generate",
                    "⏸️ Gemini prepared tailored selections for Human-in-the-Loop review…",
                    52,
                    status="completed",
                ).to_dict()
            )
        else:
            attempt = state.get("iterations", 0) + 1
            steps_out.append(
                JDPipelineStep(
                    "generate",
                    (
                        f"⚠️ AI generation skipped; using the template fallback (attempt {attempt}/{MAX_GEN_ITER})."
                        if not gemini_active
                        else f"🤖 Gemini main model building LaTeX resume (attempt {attempt}/{MAX_GEN_ITER})…"
                    ),
                    min(82, 50 + (attempt - 1) * 6),
                    status="completed" if gemini_active else "skipped",
                ).to_dict()
            )
    elif node == "review":
        review = values["review"]
        score = review.get("ats_score", review.get("score", 0))
        similarity_score = review.get("similarity_score", score)
        pct = min(85, 55 + (state.get("iterations", 0)) * 6)
        review_mode = review.get("mode", "fallback")
        groq_note = " (Groq Agent + MCP)" if review.get("groq_agent_used") else ""
        if review_mode == "ats_engine_mcp":
            review_status = "completed"
            message = (
                f"✅ Verifier{groq_note} passed (ATS: {score}/100, Similarity: {similarity_score}/100)"
                if review.get("passed")
                else f"⚠️ Verifier{groq_note}: ATS {score}/100 (need >{ATS_SCORE_THRESHOLD}), Similarity {similarity_score}/100 (need >{SIMILARITY_SCORE_THRESHOLD}) — revising…"
            )
        elif review_mode == "structural":
            review_status = "failed"
            message = f"⚠️ LaTeX structural check failed ({score}/100); routing for fix…"
        else:
            review_status = "completed" if review.get("passed") else "skipped"
            message = (
                f"✅ Verifier fallback passed (ATS: {score}/100, Similarity: {similarity_score}/100)"
                if review.get("passed")
                else f"⚠️ Verifier fallback: ATS {score}/100, Similarity {similarity_score}/100 — revising…"
            )
        data_payload: dict[str, Any] = {
            "score": score,
            "ats_score": score,
            "similarity_score": similarity_score,
            "mode": review_mode,
            "groq_agent_used": bool(review.get("groq_agent_used", False)),
            "mcp_invoked_by_groq": bool(review.get("mcp_invoked_by_groq", False)),
        }
        if not review.get("passed"):
            data_payload["feedback"] = review.get("feedback", "")
        steps_out.append(
            JDPipelineStep("review", message, pct + 2, data_payload, status=review_status).to_dict()
        )
    elif node == "compile_pdf":
        if values["pdf_success"]:
            steps_out.append(
                JDPipelineStep("pdf", "✅ PDF compiled successfully!", 95, status="completed").to_dict()
            )
        else:
            steps_out.append(
                JDPipelineStep(
                    "pdf",
                    f"⚠️ PDF compile issue: {values['pdf_error'][:100]}",
                    95,
                    status="failed",
                ).to_dict()
            )
    elif node == "persist":
        steps_out.append(
            JDPipelineStep("save", "💾 Saving to your dashboard…", 98, status="completed").to_dict()
        )
    return steps_out


async def _stream_graph_execution(
    graph_input: Any,
    *,
    state: dict[str, Any],
    user_id: str,
    company: str,
    trace_config: dict[str, Any],
) -> AsyncGenerator[dict, None]:
    async with use_user_gemini_context(user_id):
        gemini_active = has_effective_gemini(settings)
        async for update in _jd_pipeline_graph.astream(
            graph_input,
            config=trace_config,
            stream_mode="updates",
        ):
            if "__interrupt__" in update:
                interrupt_val = update["__interrupt__"][0]
                payload = getattr(interrupt_val, "value", interrupt_val)
                yield {
                    "type": "hitl_required",
                    "thread_id": state.get("thread_id"),
                    "percent": 86,
                    "message": (
                        "Verification failed — verify content and retry with a new prompt."
                        if isinstance(payload, dict) and payload.get("stage") == "verification_failed"
                        else "Review chosen projects, work experience, skills, and prompt."
                    ),
                    "hitl_payload": payload if isinstance(payload, dict) else {"value": payload},
                }
                return

            for node, values in update.items():
                if not isinstance(values, dict):
                    continue
                for step_dict in _emit_node_step(
                    node, values, state, company=company, gemini_active=gemini_active
                ):
                    yield step_dict
                state.update(values)

    result = _jd_result_from_state(state)
    yield {
        "type": "done",
        "resume_id": state.get("resume_id"),
        "thread_id": state.get("thread_id"),
        "langsmith_run_id": state.get("langsmith_run_id"),
        "review_score": result.review_score,
        "iterations": result.iterations,
        "pdf_success": result.pdf_success,
        "repos_used": len(result.github_repos),
        "needs_human_review": result.needs_human_review,
        "percent": 100,
        "message": "🎉 Resume generated and saved!",
    }


async def run_jd_pipeline_stream(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    user_id: str,
    template_key: str = "executive",
    *,
    company_url: Optional[str] = None,
    verified_company_info: Optional[str] = None,
    selected_profile_projects: Optional[list[dict]] = None,
    selected_github_repos: Optional[list[dict]] = None,
    selected_experience: Optional[list[dict]] = None,
    selected_skills: Optional[list[str]] = None,
    selected_languages: Optional[list[str]] = None,
    max_projects: int = 2,
    human_feedback: str = "",
    user_prompt: str = "",
    enable_hitl_interrupts: bool = False,
    hitl_approved: Optional[bool] = None,
    max_auto_retries: int = MAX_AUTO_RETRIES_ON_HITL,
    thread_id: Optional[str] = None,
) -> AsyncGenerator[dict, None]:
    """Stream progress updates while the new multi-agent LangGraph runs."""
    configure_langsmith_env(settings)
    state = _initial_jd_state(
        job_role,
        company,
        job_description,
        profile,
        user_id,
        template_key,
        company_url=company_url,
        verified_company_info=verified_company_info,
        selected_profile_projects=selected_profile_projects,
        selected_github_repos=selected_github_repos,
        selected_experience=selected_experience,
        selected_skills=selected_skills,
        selected_languages=selected_languages,
        max_projects=max_projects,
        human_feedback=human_feedback,
        user_prompt=user_prompt,
        enable_hitl_interrupts=enable_hitl_interrupts,
        hitl_approved=hitl_approved,
        max_auto_retries=max_auto_retries,
        thread_id=thread_id,
    )
    trace_config = build_langgraph_trace_config(
        run_name="jd_resume_pipeline_stream",
        user_id=user_id,
        thread_id=state["thread_id"],
        tags=["jd_pipeline", "sse", template_key],
        metadata={"job_role": job_role, "company": company, "template_key": template_key},
    )
    async for event in _stream_graph_execution(
        state,
        state=dict(state),
        user_id=user_id,
        company=company,
        trace_config=trace_config,
    ):
        yield event


async def resume_jd_pipeline_stream(
    *,
    thread_id: str,
    user_id: str,
    resume_payload: dict[str, Any],
) -> AsyncGenerator[dict, None]:
    """Resume a paused HITL LangGraph thread and stream SSE progress updates."""
    configure_langsmith_env(settings)
    saved_state = await get_jd_pipeline_state(thread_id)
    if not saved_state:
        raise ValueError(f"Unknown or expired HITL session thread_id '{thread_id}'.")

    company = str(saved_state.get("company") or "")
    template_key = str(
        resume_payload.get("template_key") or saved_state.get("template_key") or "executive"
    )
    trace_config = build_langgraph_trace_config(
        run_name="jd_resume_pipeline_hitl_resume_stream",
        user_id=user_id,
        thread_id=thread_id,
        tags=["jd_pipeline", "sse", "hitl_resume", template_key],
        metadata={"thread_id": thread_id, "company": company},
    )
    async for event in _stream_graph_execution(
        Command(resume=resume_payload),
        state=dict(saved_state),
        user_id=user_id,
        company=company,
        trace_config=trace_config,
    ):
        yield event


# ─────────────────────────────────────────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────────────────────────────────────────

def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:latex|json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _escape_latex(s: str) -> str:
    for ch, esc in [("&", "\\&"), ("%", "\\%"), ("$", "\\$"), ("#", "\\#"),
                    ("_", "\\_"), ("^", "\\^"), ("{", "\\{"), ("}", "\\}")]:
        s = s.replace(ch, esc)
    return s


def _deterministic_fill(template_latex: str, profile: dict, job_role: str, company: str) -> str:
    """Fill the fixed LaTeX layout with verified profile data."""
    _ = (job_role, company)
    edu = profile.get("education", [])
    exp = profile.get("experience", [])
    projs = profile.get("projects", [])

    replacements = {
        "{{NAME}}": profile.get("full_name", ""),
        "{{PHONE}}": profile.get("phone", ""),
        "{{EMAIL}}": profile.get("email", ""),
        "{{LINKEDIN}}": profile.get("linkedin", ""),
        "{{GITHUB}}": profile.get("github", ""),
        "{{EXTRA_LINKS}}": _fmt_extra_links(profile),
        "{{PROFESSIONAL_SUMMARY_SECTION}}": _fmt_profile_section(
            "Professional Summary", [profile.get("professional_summary", "")]
        ),
        "{{SKILLS}}": ", ".join(profile.get("skills", [])[:16]),
        "{{LANGUAGES}}": ", ".join(profile.get("languages", [])[:8]),
        "{{EDUCATION_ENTRIES}}": _fmt_edu(edu),
        "{{EXPERIENCE_ENTRIES}}": _fmt_exp(exp),
        "{{PROJECT_ENTRIES}}": _fmt_proj(projs),
        "{{CERTIFICATIONS_SECTION}}": _fmt_certifications(
            profile.get("certifications", [])
        ),
        "{{ACHIEVEMENTS_SECTION}}": _fmt_achievements(
            profile.get("achievements", [])
        ),
        "{{COMPETITIVE_SECTION}}": "",
    }
    result = template_latex
    for k, v in replacements.items():
        result = result.replace(
            k,
            _escape_latex(v)
            if k in ("{{NAME}}", "{{PHONE}}", "{{EMAIL}}")
            else v,
        )
    return result


def _fmt_profile_section(title: str, values: list[str]) -> str:
    content = next((value.strip() for value in values if isinstance(value, str) and value.strip()), "")
    if not content:
        return ""
    return f"\\section{{{title}}}\n{_escape_latex(content)}\n"


def _fmt_certifications(entries: list[dict]) -> str:
    lines = []
    for entry in entries[:4]:
        name = entry.get("name", "")
        details = " — ".join(
            value for value in (entry.get("issuer", ""), entry.get("date", "")) if value
        )
        text = " · ".join(value for value in (name, details) if value)
        if text:
            lines.append(f"\\item {_escape_latex(text)}")
    if not lines:
        return ""
    return "\\section{Certifications}\n\\begin{itemize}[leftmargin=0.18in, topsep=2pt, itemsep=1pt, parsep=0pt, partopsep=0pt]\n" + "\n".join(lines) + "\n\\end{itemize}\n"


def _fmt_achievements(entries: list[dict]) -> str:
    lines = []
    for entry in entries[:4]:
        title = entry.get("title", "")
        description = entry.get("description", "")
        text = ": ".join(value for value in (title, description) if value)
        if text:
            lines.append(f"\\item {_escape_latex(text)}")
    if not lines:
        return ""
    return "\\section{Achievements}\n\\begin{itemize}[leftmargin=0.18in, topsep=2pt, itemsep=1pt, parsep=0pt, partopsep=0pt]\n" + "\n".join(lines) + "\n\\end{itemize}\n"


def _fmt_extra_links(profile: dict) -> str:
    links = [
        ("Portfolio", profile.get("portfolio", "")),
        ("LeetCode", profile.get("leetcode", "")),
        ("Codeforces", profile.get("codeforces", "")),
        ("Kaggle", profile.get("kaggle", "")),
        ("Twitter", profile.get("twitter", "")),
    ]
    links.extend(
        (entry.get("label", ""), entry.get("url", ""))
        for entry in profile.get("custom_links", [])
        if isinstance(entry, dict)
    )
    formatted = [
        f"\\href{{{_escape_latex(url)}}}{{{_escape_latex(label)}}}"
        for label, url in links
        if isinstance(label, str) and label.strip() and isinstance(url, str) and url.strip()
    ]
    return (" $|$ " + " $|$ ".join(formatted)) if formatted else ""


def _fmt_exp(entries: list[dict]) -> str:
    lines = []
    for e in entries:
        if not any(e.get(field) for field in ("company", "role", "duration", "location")):
            continue
        lines.append(
            f"\\resumeSubheading{{{_escape_latex(e.get('company',''))}}}"
            f"{{{_escape_latex(e.get('duration',''))}}}"
            f"{{{_escape_latex(e.get('role',''))}}}"
            f"{{{_escape_latex(e.get('location',''))}}}"
        )
        bullets = e.get("bullets", [])[:3]
        if bullets:
            lines.append("\\resumeItemListStart")
            lines.extend(f"  \\resumeItem{{{_escape_latex(b)}}}" for b in bullets)
            lines.append("\\resumeItemListEnd")
    return "\n".join(lines)


def _fmt_edu(entries: list[dict]) -> str:
    lines = []
    for e in entries:
        if not any(e.get(field) for field in ("institution", "degree", "field", "duration")):
            continue
        degree_field = " in ".join(filter(None, (e.get("degree", ""), e.get("field", ""))))
        gpa = f"GPA: {e.get('gpa')}" if e.get("gpa") else ""
        lines.append(
            f"\\resumeSubheading{{{_escape_latex(e.get('institution',''))}}}"
            f"{{{_escape_latex(e.get('duration',''))}}}"
            f"{{{_escape_latex(degree_field)}}}"
            f"{{{_escape_latex(gpa)}}}"
        )
    return "\n".join(lines)


def _fmt_proj(entries: list[dict]) -> str:
    lines = []
    for p in entries:
        if not any(p.get(field) for field in ("name", "tech_stack", "duration")):
            continue
        lines.append(
            f"\\resumeProjectHeading{{\\textbf{{{_escape_latex(p.get('name',''))}}}"
            f"{' $|$ ' if p.get('tech_stack') else ''}"
            f"\\emph{{{_escape_latex(p.get('tech_stack',''))}}}}}"
            f"{{{_escape_latex(p.get('duration',''))}}}"
        )
        bullets = p.get("bullets", [])[:2]
        if bullets:
            lines.append("\\resumeItemListStart")
            lines.extend(f"  \\resumeItem{{{_escape_latex(b)}}}" for b in bullets)
            lines.append("\\resumeItemListEnd")
    return "\n".join(lines)
