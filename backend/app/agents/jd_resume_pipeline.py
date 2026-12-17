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

import asyncio
import base64
from collections import OrderedDict
import json
import logging
import os
from pathlib import Path
import re
import time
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

from app.agents.fallback import fallback_parse_jd
from app.agents.llm import invoke_chat, use_llm_progress_callback
from app.agents.verifier_agent import (
    compute_resume_evals,
    verify_resume_with_groq_agent,
)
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
    extract_plain_text_from_latex,
)
from app.services.github_mcp_service import fetch_github_repos
from app.services.github_oauth_service import (
    enrich_selected_github_repos_for_generation,
    get_github_oauth_status,
    get_selected_authorized_repos_for_jd,
    sanitize_repo_context_text,
)
from app.services.github_sync_service import sync_selected_repos_to_memory
from app.services.latex_templates import (
    get_compatible_core_template_key,
    get_template,
    get_template_info,
    get_template_names,
    is_overleaf_template,
    is_valid_template,
)
from app.services.template_loader import (
    is_custom_template_key,
    read_loaded_template_tex,
    resolve_custom_template_meta,
    use_user_template,
)
from app.services.pdf_service import compile_latex_to_pdf, get_pdf_page_count, validate_latex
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
logger = logging.getLogger(__name__)

_PDF_ARTIFACT_CACHE: OrderedDict[str, bytes] = OrderedDict()
_MAX_PDF_CACHE_ENTRIES = 64


def _store_thread_pdf_bytes(thread_id: Optional[str], pdf_bytes: Optional[bytes]) -> None:
    if not thread_id or not pdf_bytes:
        return
    _PDF_ARTIFACT_CACHE[thread_id] = pdf_bytes
    _PDF_ARTIFACT_CACHE.move_to_end(thread_id)
    while len(_PDF_ARTIFACT_CACHE) > _MAX_PDF_CACHE_ENTRIES:
        _PDF_ARTIFACT_CACHE.popitem(last=False)


def _get_thread_pdf_bytes(thread_id: Optional[str]) -> Optional[bytes]:
    if not thread_id:
        return None
    return _PDF_ARTIFACT_CACHE.get(thread_id)


def _pop_thread_pdf_bytes(thread_id: Optional[str]) -> Optional[bytes]:
    if not thread_id:
        return None
    return _PDF_ARTIFACT_CACHE.pop(thread_id, None)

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
        self.evals: dict[str, Any] = {}
        self.can_open_in_editor: bool = False
        self.template_key: str = "executive"
        self.template_selection_mode: str = "user_select"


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
    """Search Tavily for what the company looks for in this job role (expectations, stack, products)."""
    cleaned_url = (company_url or "").strip() or None
    domain = _extract_company_domain(cleaned_url)
    fallback_ctx = (
        f"Company: {company} ({cleaned_url}). Role: {job_role}."
        if cleaned_url
        else f"Company: {company}. Role: {job_role}."
    )
    if not settings.has_tavily:
        return fallback_ctx

    jd_terms: list[str] = []
    if job_description and job_description.strip():
        try:
            jd_terms = fallback_parse_jd(job_description).hard_skills[:5]
        except Exception:
            jd_terms = []
    jd_hint = " ".join(jd_terms)

    try:
        tavily_api_key = getattr(settings, "tavily_api_key", None)
        if tavily_api_key:
            os.environ.setdefault("TAVILY_API_KEY", str(tavily_api_key))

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
            f"{company} {domain} {job_role} hiring requirements skills expectations tech stack {jd_hint}"
            if domain
            else f"{company} {job_role} hiring requirements skills expectations tech stack {jd_hint}"
        ).strip()
        data = await asyncio.to_thread(tavily_search.invoke, {"query": query})
        answer = " ".join(str(data.get("answer") or "").split())[:350] if isinstance(data, dict) else ""
        results = (data.get("results") or []) if isinstance(data, dict) else []

        if domain and not answer and not results:
            general_search = TavilySearch(
                max_results=3,
                topic="general",
                include_answer=True,
                include_raw_content=False,
                search_depth="basic",
            )
            data = await asyncio.to_thread(
                general_search.invoke,
                {
                    "query": f"{company} {cleaned_url} {job_role} hiring requirements skills expectations tech stack {jd_hint}".strip()
                },
            )
            answer = " ".join(str(data.get("answer") or "").split())[:350] if isinstance(data, dict) else ""
            results = (data.get("results") or []) if isinstance(data, dict) else []

        snippets = "\n".join(
            f"- {str(r.get('title') or '').strip()[:80]}: {' '.join(str(r.get('content') or '').split())[:160]}"
            for r in results[:2]
            if isinstance(r, dict)
        )
        parts = [p for p in (f"Company Summary: {answer}" if answer else "", snippets) if p]
        if parts:
            return "\n".join(parts)[:750]
    except Exception as exc:
        logger.warning("Tavily web search failed for %s: %s", company, exc)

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
strictly to generate a complete, ATS-ready, single-page LaTeX resume conforming exactly to
the provided LaTeX template structure (`template_latex`).

Output:
- Return the COMPLETE compile-ready LaTeX document starting with `\\documentclass` and ending
  with `\\end{document}` (no markdown fences or commentary outside LaTeX), OR if structured
  JSON mode is required, return `{"experience_bullets": [...], "project_bullets": [...]}`.

Rules:
1. Follow the exact preamble, macros (`\\resumeSubheading`, `\\resumeProjectHeading`,
   `\\resumeItemListStart`, `\\resumeItem`), and section layout of the provided LaTeX template.
   If the selected template is an Overleaf CV template (without `{{PLACEHOLDER}}` tokens),
   preserve its visual layout, typography, colors, header style, and section structure, while
   replacing ALL sample text with the candidate's verified data and ensuring 100% self-contained
   `pdflatex` compilability (replace any non-standard custom `.cls` or missing local image files
   with standard TeX Live packages like `article`, `geometry`, `titlesec`, `xcolor`, `enumitem`,
   `tabularx`, `multicol`, `paracol`, `hyperref`, `fontawesome5`).
2. Leave ZERO unfilled `{{PLACEHOLDER}}` tokens and ZERO sample template names/text in the generated LaTeX.
3. Strict 1-Page Fit: the compiled PDF MUST fit strictly on 1 page (`page_count == 1`).
   - Max 2–3 concise bullets per role or project; max 1–2 lines (~16–22 words) per bullet.
   - Keep Professional Summary to at most 2 concise sentences (<= 40 words) if included.
   - If Previous Verifier Feedback reports `page_count > 1`, condense bullets to 1 line each and
     trim redundant words/secondary entries so the PDF compiles to 1 page.
4. Strict truthfulness: use ONLY facts present in the candidate profile or SuperMemory repo briefs.
   Never invent employers, job titles, dates, degrees, metrics, percentages, or technologies.
5. Tailor bullet points (Google XYZ / STAR style) using Tavily company/role expectations and JD
   signals so the resume aligns strongly with the target role.
6. Escape all LaTeX special characters (`&`, `%`, `$`, `#`, `_`, `^`, `{`, `}`).
7. Honor any Human-in-the-Loop feedback or custom prompt while preserving truthfulness.
""")


def _resume_generate_profile(
    profile: dict,
    github_repos: list[dict],
    max_projects: int = 2,
) -> dict:
    return _profile_with_github_projects(profile, github_repos, max_projects=max_projects)


def _extract_gemini_latex_or_json(
    raw: str,
    *,
    template_latex: str,
    profile: dict,
    job_role: str,
    company: str,
) -> str:
    """Accept full LaTeX directly from Gemini (preferred) or structured bullet JSON fallback."""
    cleaned = _strip_fences(raw)
    if "\\documentclass" in cleaned and "\\begin{document}" in cleaned and "\\end{document}" in cleaned:
        start_idx = cleaned.find("\\documentclass")
        end_idx = cleaned.rfind("\\end{document}") + len("\\end{document}")
        candidate_latex = cleaned[start_idx:end_idx].strip()
        # Strip any accidental unfilled placeholders before validation
        candidate_latex = re.sub(r"\{\{[A-Z0-9_]+\}\}", "", candidate_latex)
        valid, _issues = validate_latex(candidate_latex)
        if valid:
            return candidate_latex

    try:
        generated = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise RuntimeError("Gemini returned invalid structured resume content.") from exc
        try:
            generated = json.loads(match.group())
        except json.JSONDecodeError as nested_exc:
            raise RuntimeError("Gemini returned invalid structured resume content.") from nested_exc
    if not isinstance(generated, dict):
        raise RuntimeError("Gemini returned invalid structured resume content.")

    if isinstance(generated.get("latex"), str) and "\\documentclass" in generated["latex"]:
        candidate_latex = _strip_fences(generated["latex"])
        candidate_latex = re.sub(r"\{\{[A-Z0-9_]+\}\}", "", candidate_latex)
        valid, _issues = validate_latex(candidate_latex)
        if valid:
            return candidate_latex

    tailored_profile = _apply_generated_bullets(profile, generated)
    return _deterministic_fill(template_latex, tailored_profile, job_role, company)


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
    Gemini Main Model: combines profile, LaTeX template structure, Skills.md, Tavily company/role
    intel, SuperMemory repo summaries, and any Human-in-the-Loop feedback / new prompt to
    generate the whole tailored LaTeX resume.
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
        extra_blocks.append(f"## Company & Role Expectations (Tavily Search)\n{company_info.strip()[:800]}")
    if human_feedback and human_feedback.strip():
        extra_blocks.append(f"## Human-in-the-Loop Feedback\n{human_feedback.strip()[:1000]}")
    if user_prompt and user_prompt.strip():
        extra_blocks.append(
            f"## Custom Prompt for Building Resume in LaTeX\n{user_prompt.strip()[:1000]}"
        )
    if feedback and feedback.strip():
        extra_blocks.append(f"## Previous Verifier Feedback\n{feedback.strip()[:1000]}")
    extra_section = ("\n\n" + "\n\n".join(extra_blocks)) if extra_blocks else ""

    tpl_info = get_template_info(template_key)
    tpl_label = tpl_info.get("name") or tpl_info.get("label") or template_key
    overleaf_note = ""
    if is_overleaf_template(template_key) or "{{NAME}}" not in template_latex:
        overleaf_note = (
            f"\nNote: '{tpl_label}' is an Overleaf CV reference template. "
            "Adapt its visual design, colors, typography, and layout to the candidate's verified profile, "
            "remove all sample template text/images, and ensure self-contained pdflatex compilability."
        )

    user_msg = dedent(f"""\
## Target Role: {job_role} @ {company}
## Selected LaTeX Style: {template_key} ({tpl_label}){overleaf_note}

## Role & Company Summary
{summary}

## Selected LaTeX Template Structure ({template_key})
```latex
{template_latex[:9000]}
```

## Candidate Profile (JSON)
{profile_json}

## Relevant GitHub Projects from SuperMemory (JSON)
{repos_json}{extra_section}

Generate the complete tailored LaTeX resume conforming strictly to the LaTeX template above, with zero unfilled placeholders.
""")
    t_gen = time.monotonic()
    logger.info("[LLM-TAILOR] start template_key=%s role=%r company=%r", template_key, job_role, company)
    try:
        with use_agent_name("jd_generate"):
            raw = await invoke_chat(
                system_prompt,
                user_msg,
                temperature=0.3,
                max_tokens=4096,
            )
    except GeminiKeyBlockedError:
        raise
    except Exception as exc:
        if is_transient_gemini_error(exc):
            latex_out = _deterministic_fill(template_latex, profile, job_role, company)
            first_30 = "\n".join(latex_out.splitlines()[:30])
            logger.info(
                "[LLM-TAILOR] fallback template_key=%s dt=%.2fs chars=%d\n%s",
                template_key,
                time.monotonic() - t_gen,
                len(latex_out),
                first_30,
            )
            return latex_out
        raise

    latex_out = _extract_gemini_latex_or_json(
        raw,
        template_latex=template_latex,
        profile=profile,
        job_role=job_role,
        company=company,
    )
    first_30 = "\n".join(latex_out.splitlines()[:30])
    logger.info(
        "[LLM-TAILOR] done template_key=%s dt=%.2fs chars=%d\n%s",
        template_key,
        time.monotonic() - t_gen,
        len(latex_out),
        first_30,
    )
    return latex_out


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
    job_role: str = "",
    company: str = "",
    template_key: str = "executive",
) -> tuple[dict, bool, Optional[bytes], str]:
    """
    Verifier Agent ("ATS check with MCP and other checks"):
    Uses the Groq model acting as a tool-calling agent to invoke
    `@veriworkly/ats-engine-mcp` alongside LaTeX/PDF/content/eval checks.
    """
    return await verify_resume_with_groq_agent(
        latex_source=latex_source,
        job_description=job_description,
        summary=summary,
        profile=profile,
        user_id=user_id,
        job_role=job_role,
        company=company,
        template_key=template_key,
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
    template_selection_mode: str
    template_rationale: str
    template_latex: str
    template_dir: Optional[str]
    skills_md: str

    # Tavily + JD Summary
    verified_company_info: Optional[str]
    company_info: str
    web_search_status: str
    web_search_reason: str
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
    candidate_github_repos: list[dict]
    github_fetch_status: str
    github_fetch_error: str
    github_fetch_count: int
    github_fetch_source: str
    repo_distiller_stats: dict

    # Gemini <-> Human in the LOOP
    enable_hitl_interrupts: bool
    hitl_approved: bool
    hitl_stage: str
    hitl_next_action: str
    hitl_rounds: int
    hitl_aborted: bool
    human_feedback: str
    user_prompt: str
    proposed_plan: dict
    hitl_payload: dict
    needs_human_review: bool

    # Generation, Evals & Verifier Agent
    latex_source: str
    evals: dict
    generation_error: str
    feedback: str
    review: dict
    prev_similarity_score: int
    iterations: int
    max_auto_retries: int
    pdf_success: bool
    pdf_bytes: Optional[bytes]
    pdf_size_bytes: int
    page_count: Optional[int]
    pdf_error: str

    # Persistence & Tracing
    resume_id: Optional[str]
    thread_id: Optional[str]
    langsmith_run_id: Optional[str]


async def _agent_select_template(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict[str, Any],
    *,
    exclude_key: Optional[str] = None,
) -> tuple[str, str]:
    """
    Template with Agent Select: choose the best LaTeX style among
    ('executive', 'modern', 'classic', 'compact') based on role, JD, and profile density.
    """
    available = [k for k in get_template_names() if k != exclude_key] or get_template_names()
    role_low = (job_role or "").lower()
    jd_low = (job_description or "").lower()
    exp_count = len(profile.get("experience") or [])
    proj_count = len(profile.get("projects") or [])

    if any(tok in role_low or tok in jd_low for tok in ("research", "phd", "academic", "professor", "scientist")) and "classic" in available:
        det_key, det_reason = "classic", "Academic/research role suits Classic Serif Academic."
    elif (exp_count + proj_count >= 5 or any(tok in role_low for tok in ("staff", "principal", "senior", "lead", "architect"))) and "compact" in available:
        det_key, det_reason = "compact", "Senior/multi-project density suits Compact Two-Column."
    elif any(tok in role_low or tok in jd_low for tok in ("frontend", "ui", "ux", "product", "startup", "ai", "ml", "fullstack")) and "modern" in available:
        det_key, det_reason = "modern", "Product/AI engineering role suits Modern Tech Minimal."
    elif "executive" in available:
        det_key, det_reason = "executive", "Single-column Executive Monochrome is the ATS gold standard."
    else:
        det_key, det_reason = available[0], f"Selected '{available[0]}' template."

    if not has_effective_gemini(settings):
        return det_key, det_reason

    try:
        sys_msg = (
            "Pick the best LaTeX resume template key from: "
            f"{', '.join(available)}. "
            'Return ONLY JSON: {"template_key": "<key>", "rationale": "<1 short sentence>"}.'
        )
        usr_msg = (
            f"Role: {job_role} @ {company}\n"
            f"Experience entries: {exp_count}, Project entries: {proj_count}\n"
            f"JD excerpt: {(job_description or '')[:500]}"
        )
        with use_agent_name("template_selector"):
            raw = await invoke_chat(sys_msg, usr_msg, temperature=0.1, max_tokens=120)
        parsed = json.loads(_strip_fences(raw))
        chosen = str(parsed.get("template_key") or "").strip().lower()
        if chosen in available:
            return chosen, str(parsed.get("rationale") or det_reason).strip()
    except GeminiKeyBlockedError:
        raise
    except Exception:
        pass

    return det_key, det_reason


async def _select_jd_template(state: JDPipelineState) -> dict:
    """
    Resolve LaTeX style template (supports both User Select and Agent Select when
    requested_template_key is 'auto' / 'agent_select' / empty) and load `Skills.md`.
    """
    t_tpl = time.monotonic()
    requested = (state.get("requested_template_key") or "").strip().lower()
    raw_dir = state.get("template_dir")
    if requested in ("", "auto", "agent_select", "agent"):
        template_key, rationale = await _agent_select_template(
            state.get("job_role", ""),
            state.get("company", ""),
            state.get("job_description", ""),
            state.get("profile") or {},
        )
        selection_mode = "agent_select"
    elif is_custom_template_key(requested):
        custom_meta = await resolve_custom_template_meta(requested, state.get("user_id"))
        if custom_meta or (raw_dir and Path(raw_dir).exists()):
            template_key = requested
            tpl_name = (custom_meta or {}).get("name") or (custom_meta or {}).get("label") or requested
            rationale = f"User selected custom template '{tpl_name}'."
            selection_mode = "user_select"
        else:
            template_key = "executive"
            rationale = "Custom template not found; defaulted to 'executive' ATS LaTeX template."
            selection_mode = "user_select"
    elif is_valid_template(requested):
        template_key = requested
        tpl_info = get_template_info(template_key)
        tpl_name = tpl_info.get("name") or tpl_info.get("label") or template_key
        rationale = f"User selected '{tpl_name}' LaTeX template."
        selection_mode = "user_select"
    else:
        template_key = "executive"
        rationale = "Defaulted to 'executive' ATS LaTeX template."
        selection_mode = "user_select"

    # Never load raw Overleaf .tex from memory; read only if already staged in ephemeral temp_dir
    template_latex = ""
    if raw_dir and Path(raw_dir).exists():
        template_latex = read_loaded_template_tex(Path(raw_dir))
    elif is_custom_template_key(template_key):
        custom_meta = await resolve_custom_template_meta(template_key, state.get("user_id"))
        if custom_meta:
            template_latex = str(custom_meta.get("latex_source") or "")
    elif not is_overleaf_template(template_key):
        template_latex = get_template(template_key)

    logger.info(
        "[GEN-TRACE] template metadata resolved requested=%s key=%s mode=%s staged=%s dt=%.3fs",
        requested,
        template_key,
        selection_mode,
        bool(template_latex),
        time.monotonic() - t_tpl,
    )
    skills_md = load_resume_skills_md()
    return {
        "template_key": template_key,
        "template_selection_mode": selection_mode,
        "template_rationale": rationale,
        "template_latex": template_latex,
        "skills_md": skills_md,
        "iterations": state.get("iterations", 0),
        "hitl_rounds": state.get("hitl_rounds", 0),
        "feedback": state.get("feedback", ""),
        "langsmith_run_id": get_current_langsmith_run_id() or state.get("langsmith_run_id"),
    }


async def _search_company(state: JDPipelineState) -> dict:
    """Run Tavily Search from JD & Title (unless user verified company info in HITL)."""
    company = state["company"]
    job_role = state["job_role"]
    verified = state.get("verified_company_info")
    if isinstance(verified, str) and verified.strip():
        cleaned_verified = verified.strip()
        bare_placeholders = {
            f"{company} — {job_role}".strip(),
            f"{company} - {job_role}".strip(),
            f"Company: {company}. Role: {job_role}.".strip(),
        }
        if cleaned_verified not in bare_placeholders or not settings.has_tavily:
            return {
                "company_info": cleaned_verified,
                "web_search_status": "skipped",
                "web_search_reason": "verified_hitl",
            }

    if not settings.has_tavily:
        company_info = await _web_search_agent(
            job_role,
            company,
            state["job_description"],
            company_url=state.get("company_url"),
        )
        return {
            "company_info": company_info,
            "web_search_status": "skipped",
            "web_search_reason": "tavily_unconfigured",
        }

    company_info = await _web_search_agent(
        job_role,
        company,
        state["job_description"],
        company_url=state.get("company_url"),
    )
    tavily_returned_intel = bool(
        company_info
        and (
            "Company Summary:" in company_info
            or "\n-" in company_info
            or not company_info.startswith(f"Company: {company}")
        )
    )
    return {
        "company_info": company_info,
        "web_search_status": "completed" if tavily_returned_intel else "skipped",
        "web_search_reason": "tavily" if tavily_returned_intel else "tavily_empty",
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
            "candidate_github_repos": chosen,
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(chosen),
            "github_fetch_source": "hitl_selected",
        }

    user_id = state.get("user_id")
    summary = (
        state.get("summary")
        or state.get("job_description")
        or f"{state.get('job_role', '')} {state.get('company', '')}"
    ).strip()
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
            "candidate_github_repos": sm_candidates[:8],
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(sm_candidates),
            "github_fetch_source": "supermemory",
        }

    # 2) Fallback: MongoDB cached synced briefs (or inline profile.github_synced_repos)
    cached_briefs = await _load_cached_synced_repos(user_id)
    if not cached_briefs:
        inline_cached = (profile or {}).get("github_synced_repos") or []
        cached_briefs = [r for r in inline_cached if isinstance(r, dict) and r.get("name")]
    if cached_briefs:
        top_4 = rerank_repo_candidates(cached_briefs[:8], summary, top_k=4)
        return {
            "github_repos": top_4,
            "candidate_github_repos": cached_briefs[:8],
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
            "candidate_github_repos": merged[:8],
            "github_fetch_status": "completed",
            "github_fetch_error": "",
            "github_fetch_count": len(merged),
            "github_fetch_source": "github_api",
        }

    return {
        "github_repos": [],
        "candidate_github_repos": [],
        "github_fetch_status": status,
        "github_fetch_error": oauth_warning or error,
        "github_fetch_count": 0,
        "github_fetch_source": "none",
    }


def _build_hitl_plan(state: JDPipelineState) -> dict[str, Any]:
    essential = state.get("essential_profile") or {}
    repos = state.get("github_repos") or []
    candidate_repos = state.get("candidate_github_repos") or repos
    return {
        "chosen_profile_projects": list(essential.get("projects") or []),
        "chosen_github_repos": list(repos),
        "candidate_github_repos": list(candidate_repos),
        "work_experience": list(essential.get("experience") or []),
        "skills": list(essential.get("skills") or []),
        "languages": list(essential.get("languages") or []),
        "template_key": state.get("template_key", "executive"),
        "template_selection_mode": state.get("template_selection_mode", "user_select"),
        "template_rationale": state.get("template_rationale", ""),
        "available_templates": [*get_template_names(), "auto"],
        "company_info": state.get("company_info", ""),
        "summary": state.get("summary", ""),
        "max_projects": int(state.get("max_projects", 2)),
    }


def _build_hitl_options(state: JDPipelineState, stage: str, evals: dict[str, Any]) -> dict[str, Any]:
    review = state.get("review") or {}
    candidate_repos = state.get("candidate_github_repos") or state.get("github_repos") or []
    return {
        "approve_sample": stage == "sample_review",
        "feedback_and_new_prompt": True,
        "try_different_template": {
            "current": state.get("template_key", "executive"),
            "selection_mode": state.get("template_selection_mode", "user_select"),
            "available_templates": [*get_template_names(), "auto"],
        },
        "search_different_github_repo": {
            "current_repos": [
                str(r.get("full_name") or r.get("name") or "")
                for r in (state.get("github_repos") or [])
                if isinstance(r, dict)
            ],
            "candidate_repos": list(candidate_repos),
            "supports_repo_search_query": True,
        },
        "checks_and_evals": {
            "ats_score": review.get("ats_score"),
            "jd_match_score": evals.get("jd_match_eval", {}).get("jd_match_score"),
            "keyword_coverage_pct": evals.get("jd_match_eval", {}).get("keyword_coverage_pct"),
            "can_open_in_editor": evals.get("editor_eval", {}).get("can_open_in_editor"),
        },
    }


async def _gemini_main_node(state: JDPipelineState) -> dict:
    """
    Gemini - as main model:
    Receives profile, selected LaTeX template structure (loaded ephemerally via use_template),
    Skills.md, Tavily Search, SuperMemory, and any Human-in-the-Loop feedback/new prompt,
    and generates the whole tailored LaTeX resume.
    """
    template_key = state.get("template_key", "executive")
    staged_dir = state.get("template_dir")
    try:
        if staged_dir and Path(staged_dir).exists():
            temp_dir = Path(staged_dir)
            effective_tpl_latex = (state.get("template_latex") or "").strip() or read_loaded_template_tex(temp_dir)
            latex_source = await _resume_generate_agent(
                job_role=state["job_role"],
                company=state["company"],
                summary=state["summary"],
                profile=state["essential_profile"],
                github_repos=state["github_repos"],
                template_latex=effective_tpl_latex,
                feedback=state.get("feedback", ""),
                max_projects=max(0, int(state.get("max_projects", 2))),
                skills_md=state.get("skills_md", ""),
                company_info=state.get("company_info", ""),
                user_prompt=state.get("user_prompt", ""),
                human_feedback=state.get("human_feedback", ""),
                template_key=template_key,
            )
            (temp_dir / "tailored.tex").write_text(latex_source, encoding="utf-8")
        else:
            async with use_user_template(template_key, state.get("user_id")) as temp_dir:
                effective_tpl_latex = read_loaded_template_tex(temp_dir) or state.get("template_latex") or get_template(template_key)
                latex_source = await _resume_generate_agent(
                    job_role=state["job_role"],
                    company=state["company"],
                    summary=state["summary"],
                    profile=state["essential_profile"],
                    github_repos=state["github_repos"],
                    template_latex=effective_tpl_latex,
                    feedback=state.get("feedback", ""),
                    max_projects=max(0, int(state.get("max_projects", 2))),
                    skills_md=state.get("skills_md", ""),
                    company_info=state.get("company_info", ""),
                    user_prompt=state.get("user_prompt", ""),
                    human_feedback=state.get("human_feedback", ""),
                    template_key=template_key,
                )
                (temp_dir / "tailored.tex").write_text(latex_source, encoding="utf-8")

        sample_evals = compute_resume_evals(
            latex_source=latex_source,
            job_description=state.get("job_description") or state.get("summary", ""),
            job_role=state.get("job_role", ""),
            company=state.get("company", ""),
            template_key=template_key,
            profile=state.get("essential_profile"),
        )
        plan = _build_hitl_plan(state)
        needs_sample_review = bool(state.get("enable_hitl_interrupts")) and not bool(
            state.get("hitl_approved", False)
        )
        return {
            "latex_source": latex_source,
            "evals": sample_evals,
            "proposed_plan": plan,
            "generation_error": "",
            "hitl_stage": "sample_review" if needs_sample_review else "none",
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


async def _search_different_repos_for_hitl(
    state: JDPipelineState,
    *,
    repo_search_query: str = "",
    exclude_current: bool = False,
    max_slots: int = 2,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Search SuperMemory / cached briefs / GitHub API for different repositories when the
    human selects 'search different GitHub repo' during HITL review.
    """
    user_id = state.get("user_id") or ""
    effective_query = (repo_search_query or state.get("summary") or state.get("job_description") or "").strip()
    current_keys = {
        str(r.get("url") or r.get("full_name") or r.get("name") or "").lower()
        for r in (state.get("github_repos") or [])
        if isinstance(r, dict)
    }

    candidates: list[dict[str, Any]] = []
    if user_id and effective_query:
        async with use_user_supermemory_context(user_id):
            candidates = await search_relevant_repos(user_id, effective_query, limit=8)

    if not candidates:
        candidates = list(state.get("candidate_github_repos") or [])
    if not candidates:
        candidates = await _load_cached_synced_repos(user_id)
    if not candidates:
        github_username = state.get("github_username") or _extract_github_username(state.get("profile") or {})
        gh_repos, _status, _err = await _github_repo_agent(github_username, effective_query, limit=8)
        candidates = gh_repos

    filtered = list(candidates)
    if exclude_current and current_keys:
        alt = [
            r
            for r in candidates
            if str(r.get("url") or r.get("full_name") or r.get("name") or "").lower() not in current_keys
        ]
        if alt:
            filtered = alt

    reranked = rerank_repo_candidates(filtered[:8], effective_query, top_k=max(1, max_slots))
    return reranked[:max(0, max_slots)], candidates[:8]


async def _human_in_the_loop_node(state: JDPipelineState) -> dict:
    """
    Human in the LOOP:
    Pauses the LangGraph via `interrupt(...)` after Gemini generates the sample resume
    (`sample_review`) OR after the Groq Verifier reports a low ATS score / failure
    (`verification_failed`). Presents the generated LaTeX, evals (JD match, ATS score,
    editor compatibility), and options (approve, feedback/new prompt, try a different
    template, or search a different GitHub repo).
    """
    stage = state.get("hitl_stage") or "sample_review"
    latex_source = state.get("latex_source", "")
    evals = state.get("evals") or compute_resume_evals(
        latex_source=latex_source,
        job_description=state.get("job_description") or state.get("summary", ""),
        job_role=state.get("job_role", ""),
        company=state.get("company", ""),
        template_key=state.get("template_key", "executive"),
        profile=state.get("essential_profile"),
        pdf_success=bool(state.get("pdf_success", False)),
        pdf_error=state.get("pdf_error", ""),
    )
    payload = {
        "stage": stage,
        "thread_id": state.get("thread_id", ""),
        "plan": state.get("proposed_plan") or _build_hitl_plan(state),
        "latex_source": latex_source,
        "plain_text_preview": extract_plain_text_from_latex(latex_source),
        "evals": evals,
        "options": _build_hitl_options(state, stage, evals),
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
            "hitl_next_action": "compile_pdf",
            "needs_human_review": True,
            "hitl_payload": payload,
            "hitl_rounds": state.get("hitl_rounds", 0) + 1,
        }

    approved_flag = bool(resume_data.get("approved", True))
    updates: dict[str, Any] = {
        "hitl_aborted": False,
        "hitl_rounds": state.get("hitl_rounds", 0) + 1,
        "hitl_approved": approved_flag,
        "generation_error": "",
        "needs_human_review": False,
        "hitl_payload": {},
    }

    needs_regeneration = False

    if "human_feedback" in resume_data:
        fb = str(resume_data.get("human_feedback") or "")
        updates["human_feedback"] = fb
        if fb.strip():
            needs_regeneration = True
    if "user_prompt" in resume_data or "new_prompt" in resume_data:
        up = str(resume_data.get("user_prompt") or resume_data.get("new_prompt") or "")
        updates["user_prompt"] = up
        if up.strip():
            needs_regeneration = True
    if "verified_company_info" in resume_data and resume_data["verified_company_info"] is not None:
        info = str(resume_data["verified_company_info"]).strip()
        updates["verified_company_info"] = info
        updates["company_info"] = info
        if info and info != (state.get("company_info") or "").strip():
            needs_regeneration = True

    req_template = resume_data.get("template_key")
    if isinstance(req_template, str) and req_template.strip():
        cleaned_tpl = req_template.strip().lower()
        if cleaned_tpl in ("auto", "agent_select", "agent"):
            chosen_key, rationale = await _agent_select_template(
                state.get("job_role", ""),
                state.get("company", ""),
                state.get("job_description", ""),
                state.get("profile") or {},
                exclude_key=state.get("template_key"),
            )
            updates["template_key"] = chosen_key
            updates["template_selection_mode"] = "agent_select"
            updates["template_rationale"] = rationale
            updates["template_latex"] = ""
            updates["template_dir"] = None
            needs_regeneration = True
        elif is_valid_template(cleaned_tpl) and cleaned_tpl != state.get("template_key"):
            updates["template_key"] = cleaned_tpl
            updates["template_selection_mode"] = "user_select"
            tpl_info = get_template_info(cleaned_tpl)
            tpl_name = tpl_info.get("name") or tpl_info.get("label") or cleaned_tpl
            updates["template_rationale"] = f"User switched to '{tpl_name}' LaTeX template."
            updates["template_latex"] = ""
            updates["template_dir"] = None
            needs_regeneration = True

    max_projects = int(resume_data.get("max_projects", state.get("max_projects", 2)))
    updates["max_projects"] = max(0, max_projects)

    essential = dict(state.get("essential_profile") or {})
    if "selected_profile_projects" in resume_data and resume_data["selected_profile_projects"] is not None:
        sel_proj = list(resume_data["selected_profile_projects"])[:updates["max_projects"]]
        updates["selected_profile_projects"] = sel_proj
        essential["projects"] = sel_proj
        needs_regeneration = True
    if "selected_experience" in resume_data and resume_data["selected_experience"] is not None:
        sel_exp = list(resume_data["selected_experience"])
        updates["selected_experience"] = sel_exp
        essential["experience"] = sel_exp
        needs_regeneration = True
    if "selected_skills" in resume_data and resume_data["selected_skills"] is not None:
        sel_skills = list(resume_data["selected_skills"])
        updates["selected_skills"] = sel_skills
        essential["skills"] = sel_skills
        needs_regeneration = True
    if "selected_languages" in resume_data and resume_data["selected_languages"] is not None:
        sel_langs = list(resume_data["selected_languages"])
        updates["selected_languages"] = sel_langs
        essential["languages"] = sel_langs
        needs_regeneration = True
    updates["essential_profile"] = essential

    slots = max(0, updates["max_projects"] - len(essential.get("projects", [])))
    repo_search_query = str(resume_data.get("repo_search_query") or "").strip()
    search_different = bool(resume_data.get("search_different_repos", False))

    if "selected_github_repos" in resume_data and resume_data["selected_github_repos"] is not None:
        chosen_gh = list(resume_data["selected_github_repos"])[:slots]
        chosen_gh, _ = await enrich_selected_github_repos_for_generation(
            state.get("user_id", ""),
            chosen_gh,
        )
        updates["selected_github_repos"] = chosen_gh
        updates["github_repos"] = chosen_gh
        needs_regeneration = True
    elif repo_search_query or search_different:
        chosen_gh, pool = await _search_different_repos_for_hitl(
            state,
            repo_search_query=repo_search_query,
            exclude_current=search_different,
            max_slots=max(1, slots),
        )
        updates["github_repos"] = chosen_gh[:slots] if slots > 0 else chosen_gh
        updates["candidate_github_repos"] = pool
        needs_regeneration = True

    if stage == "verification_failed":
        # Reset auto-retry counter and regenerate before running Verifier again
        updates["iterations"] = 0
        updates["hitl_next_action"] = "generate"
    elif approved_flag and not needs_regeneration and bool((latex_source or "").strip()):
        # Human liked the sample generated resume as-is -> go straight to Groq Verifier Agent!
        updates["hitl_next_action"] = "verifier"
    else:
        updates["hitl_next_action"] = "generate"

    return updates


def _route_after_hitl(state: JDPipelineState) -> str:
    if state.get("hitl_aborted"):
        return "compile_pdf"
    if state.get("hitl_next_action") == "verifier":
        return "verifier"
    return "generate"


async def _review_jd_resume(state: JDPipelineState) -> dict:
    """Verifier Agent node: same Groq model acts as agent invoking MCP + other checks + evals."""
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
        job_role=state.get("job_role", ""),
        company=state.get("company", ""),
        template_key=state.get("template_key", "executive"),
    )
    iterations = state.get("iterations", 0) + 1
    passed = bool(review.get("passed"))
    _store_thread_pdf_bytes(state.get("thread_id"), pdf_bytes)
    return {
        "review": review,
        "evals": review.get("evals") or state.get("evals") or {},
        "prev_similarity_score": prev_sim,
        "iterations": iterations,
        "feedback": review.get("feedback", ""),
        "pdf_success": pdf_success,
        "pdf_size_bytes": len(pdf_bytes) if pdf_bytes else 0,
        "page_count": review.get("page_count"),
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
    cached_pdf = state.get("pdf_bytes") or _get_thread_pdf_bytes(state.get("thread_id"))
    if state.get("pdf_success") and cached_pdf:
        return {
            "pdf_success": True,
            "pdf_size_bytes": len(cached_pdf),
            "page_count": state.get("page_count") or get_pdf_page_count(cached_pdf),
            "pdf_error": "",
        }
    if not (state.get("latex_source") or "").strip():
        return {
            "pdf_success": False,
            "pdf_size_bytes": 0,
            "page_count": None,
            "pdf_error": state.get("generation_error") or "No LaTeX source generated.",
        }
    pdf_success, pdf_bytes, pdf_error = await compile_latex_to_pdf(state["latex_source"])
    staged_dir = state.get("template_dir")
    if pdf_success and pdf_bytes and staged_dir and Path(staged_dir).exists():
        pdf_path = Path(staged_dir) / "tailored.pdf"
        pdf_path.write_bytes(pdf_bytes)
        pdf_bytes = pdf_path.read_bytes()
    _store_thread_pdf_bytes(state.get("thread_id"), pdf_bytes)
    return {
        "pdf_success": pdf_success,
        "pdf_size_bytes": len(pdf_bytes) if pdf_bytes else 0,
        "page_count": get_pdf_page_count(pdf_bytes) if pdf_success and pdf_bytes else None,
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
    effective_pdf = state.get("pdf_bytes") or _get_thread_pdf_bytes(state.get("thread_id"))
    doc = {
        "user_id": state["user_id"],
        "title": f"{state['job_role']} @ {state['company']}",
        "job_role": state["job_role"],
        "company": state["company"],
        "job_description": state["job_description"][:2000],
        "template_key": state["template_key"],
        "template_selection_mode": state.get("template_selection_mode", "user_select"),
        "template_rationale": state.get("template_rationale", ""),
        "latex_output": state.get("latex_source", ""),
        "pdf_base64": (
            base64.b64encode(effective_pdf).decode()
            if effective_pdf
            else None
        ),
        "verified": review.get("passed", False),
        "verification_score": review.get("score", 0),
        "verification_notes": review.get("feedback", ""),
        "jd_match_score": review.get("similarity_score", review.get("score", 0)),
        "ats_score": review.get("ats_score", review.get("score", 0)),
        "evals": review.get("evals") or state.get("evals") or {},
        "can_open_in_editor": bool(
            review.get(
                "can_open_in_editor",
                (state.get("evals") or {}).get("editor_eval", {}).get("can_open_in_editor", False),
            )
        ),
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
        {
            "generate": "generate",
            "verifier": "review",
            "compile_pdf": "compile_pdf",
        },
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
    template_dir: Optional[str] = None,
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
        "template_dir": template_dir,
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


def _jd_result_from_state(state: dict[str, Any], *, pop_pdf: bool = False) -> JDPipelineResult:
    result = JDPipelineResult()
    result.summary = state.get("summary", "")
    result.github_repos = state.get("github_repos", [])
    result.final_latex = state.get("latex_source", "")
    tid = state.get("thread_id")
    result.pdf_bytes = state.get("pdf_bytes") or (
        _pop_thread_pdf_bytes(tid) if pop_pdf else _get_thread_pdf_bytes(tid)
    )
    result.pdf_success = bool(state.get("pdf_success", False))
    result.pdf_error = state.get("pdf_error", "")
    review = state.get("review") or {}
    evals = review.get("evals") or state.get("evals") or {}
    result.review = review
    result.evals = evals
    result.can_open_in_editor = bool(
        review.get(
            "can_open_in_editor",
            evals.get("editor_eval", {}).get("can_open_in_editor", False),
        )
    )
    result.template_key = state.get("template_key", "executive")
    result.template_selection_mode = state.get("template_selection_mode", "user_select")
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
    github_username = _extract_github_username(profile)
    quick_summary = _fallback_structured_summary(
        company, job_role, _compact_jd_for_summary(job_description, max_chars=800)
    )

    async def _safe_oauth_status():
        try:
            return await get_github_oauth_status(user_id)
        except RuntimeError:
            return None

    async def _safe_cached_briefs():
        cached = await _load_cached_synced_repos(user_id)
        if not cached:
            inline = (profile or {}).get("github_synced_repos") or []
            cached = [r for r in inline if isinstance(r, dict) and r.get("name")]
        return cached

    # Phase 1: Run Tavily web search, OAuth status, MongoDB cache, and GitHub public repo fetch concurrently
    company_info, oauth_info, cached_briefs, gh_tuple = await asyncio.gather(
        _web_search_agent(
            job_role,
            company,
            job_description,
            company_url=company_url,
        ),
        _safe_oauth_status(),
        _safe_cached_briefs(),
        _github_repo_agent(github_username, quick_summary, limit=max_repos),
    )
    repos, gh_status, gh_error = gh_tuple

    # Phase 2: Summarize JD + company intel with Gemini, then search SuperMemory + authorized OAuth repos concurrently
    async with use_user_gemini_context(user_id):
        summary = await _summary_agent(company_info, company, job_role, job_description)

    async def _fetch_sm() -> list[dict]:
        if not user_id:
            return []
        async with use_user_supermemory_context(user_id):
            return await search_relevant_repos(user_id, summary, limit=max_repos)

    async def _fetch_authorized():
        try:
            return await get_selected_authorized_repos_for_jd(
                user_id,
                summary=summary,
                limit=max_repos,
            )
        except RuntimeError:
            return [], "not_configured", ""

    sm_repos, (authorized_repos, auth_status, oauth_warning) = await asyncio.gather(
        _fetch_sm(),
        _fetch_authorized(),
    )

    oauth_connected = bool(oauth_info and oauth_info.connected)
    oauth_status = oauth_info.status if oauth_info else "not_configured"
    oauth_login = oauth_info.github_login if oauth_info else ""
    selected_count = len(oauth_info.selected_repos) if oauth_info else 0
    if auth_status in ("revoked", "insufficient_scope", "rate_limited"):
        oauth_status = auth_status

    merged_repos: list[dict] = []
    seen_keys: set[str] = set()
    for repo in [*sm_repos, *authorized_repos, *cached_briefs, *repos]:
        key = str(repo.get("url") or repo.get("full_name") or repo.get("name") or "").lower()
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        merged_repos.append(repo)

    effective_status = (
        "completed"
        if (sm_repos or authorized_repos or cached_briefs) and gh_status != "completed"
        else gh_status
    )
    tavily_used = bool(settings.has_tavily) and (
        "Company Summary:" in company_info
        or "\n-" in company_info
        or not company_info.startswith(f"Company: {company}")
    )
    return {
        "company": company,
        "company_url": (company_url or "").strip(),
        "job_role": job_role,
        "company_info": company_info,
        "tavily_used": tavily_used,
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

    return _jd_result_from_state(state, pop_pdf=True)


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

    return _jd_result_from_state(state, pop_pdf=True)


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
        ws_status = values.get("web_search_status")
        ws_reason = values.get("web_search_reason", "")
        if ws_status == "skipped":
            if ws_reason == "verified_hitl":
                ws_msg = f"ℹ️ Using verified company info for {target_label} (Tavily search skipped)."
            else:
                ws_msg = f"⚠️ Web search skipped; using job description context for {target_label}."
            ws_step_status = "skipped"
        else:
            ws_msg = f"🔍 Searched the web for {target_label} via Tavily."
            ws_step_status = "completed"
        steps_out.append(
            JDPipelineStep(
                "web_search",
                ws_msg,
                5,
                {"reason": ws_reason or "tavily"},
                status=ws_step_status,
            ).to_dict()
        )
    elif node == "summary":
        steps_out.append(
            JDPipelineStep(
                "summary",
                (
                    "⚠️ AI summary skipped; using a concise job-description fallback."
                    if not gemini_active
                    else "📝 Summarised company intel & JD signals…"
                ),
                20,
                status="completed" if gemini_active else "skipped",
            ).to_dict()
        )
        if state.get("selected_github_repos") is None:
            steps_out.append(
                JDPipelineStep(
                    "github",
                    "🔍 Searching synced GitHub memories via SuperMemory and ranking top projects...",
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
        elif fetch_source == "hitl_selected":
            github_message = (
                f"Using {len(repos)} selected GitHub repo{'s' if len(repos) != 1 else ''} from review."
                if repos
                else "Using selected profile projects (0 GitHub repo slots remaining)."
            )
            github_status = "completed" if repos else "skipped"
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
        attempt = state.get("iterations", 0) + 1
        tpl_mode = state.get("template_selection_mode", "user_select")
        tpl_key = state.get("template_key", "executive")
        if values.get("hitl_stage") == "sample_review":
            steps_out.append(
                JDPipelineStep(
                    "generate",
                    f"⏸️ Gemini generated sample LaTeX resume ({tpl_key}, {tpl_mode}) for Human-in-the-Loop review…",
                    65,
                    {
                        "template_key": tpl_key,
                        "template_selection_mode": tpl_mode,
                        "evals": values.get("evals") or {},
                    },
                    status="completed",
                ).to_dict()
            )
        else:
            steps_out.append(
                JDPipelineStep(
                    "generate",
                    (
                        f"⚠️ AI generation skipped; using the template fallback (attempt {attempt}/{MAX_GEN_ITER})."
                        if not gemini_active
                        else f"🤖 Gemini main model building LaTeX resume (attempt {attempt}/{MAX_GEN_ITER})…"
                    ),
                    min(82, 50 + (attempt - 1) * 6),
                    {
                        "template_key": tpl_key,
                        "template_selection_mode": tpl_mode,
                    },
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
            "page_count": review.get("page_count"),
            "mode": review_mode,
            "groq_agent_used": bool(review.get("groq_agent_used", False)),
            "mcp_invoked_by_groq": bool(review.get("mcp_invoked_by_groq", False)),
            "evals": review.get("evals") or {},
            "can_open_in_editor": bool(review.get("can_open_in_editor", False)),
        }
        if not review.get("passed"):
            data_payload["feedback"] = review.get("feedback", "")
        steps_out.append(
            JDPipelineStep("review", message, pct + 2, data_payload, status=review_status).to_dict()
        )
    elif node == "compile_pdf":
        if values["pdf_success"]:
            steps_out.append(
                JDPipelineStep(
                    "pdf",
                    "✅ PDF compiled successfully!",
                    95,
                    {
                        "page_count": values.get("page_count"),
                        "pdf_size_bytes": values.get("pdf_size_bytes", 0),
                    },
                    status="completed",
                ).to_dict()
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
        t_stream_start = time.monotonic()
        t_last_node = t_stream_start
        last_percent = 5
        tpl_label = str(state.get("template_key") or "executive")

        yield JDPipelineStep(
            "pipeline",
            f"🚀 Starting AI resume pipeline for {company or 'target role'} ({tpl_label})…",
            last_percent,
            status="running",
        ).to_dict()

        event_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def _on_llm_progress(ev: dict[str, Any]) -> None:
            provider = str(ev.get("provider") or "gemini").lower()
            provider_label = "Groq" if provider == "groq" else "Gemini"
            phase = str(ev.get("phase") or "calling")
            model = str(ev.get("model") or "")
            raw_agent = str(ev.get("agent") or "")
            if provider == "groq":
                ui_agent = "review"
                step_pct = max(last_percent, 75)
            elif "summary" in raw_agent:
                ui_agent = "summary"
                step_pct = max(last_percent, 22)
            else:
                ui_agent = "generate"
                step_pct = max(last_percent, 52)

            if phase == "retrying":
                attempt = ev.get("attempt", 1)
                max_attempts = ev.get("max_attempts", 4)
                delay = ev.get("delay_seconds", 0)
                next_model = str(ev.get("next_model") or model)
                switch_note = f", next: {next_model}" if next_model and next_model != model else ""
                msg = (
                    f"⏳ {provider_label} ({model}) busy — exponential backoff {delay}s "
                    f"(retry {attempt}/{max_attempts}{switch_note})…"
                )
                payload_data = {
                    "retrying": True,
                    "provider": provider,
                    "model": model,
                    "next_model": next_model,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "delay_seconds": delay,
                }
            elif phase == "fallback":
                msg = f"🔄 {provider_label} primary model busy — falling back to {model}…"
                payload_data = {"provider": provider, "model": model, "fallback": True}
            else:
                msg = (
                    f"🔍 {provider_label} ({model}) verifying ATS & MCP checks…"
                    if provider == "groq"
                    else f"🤖 {provider_label} ({model}) drafting tailored output…"
                )
                payload_data = {"provider": provider, "model": model}

            event_queue.put_nowait(
                (
                    "llm",
                    JDPipelineStep(
                        ui_agent,
                        msg,
                        step_pct,
                        payload_data,
                        status="running",
                    ).to_dict(),
                )
            )

        async def _pump_graph() -> None:
            try:
                with use_llm_progress_callback(_on_llm_progress):
                    async for update in _jd_pipeline_graph.astream(
                        graph_input,
                        config=trace_config,
                        stream_mode="updates",
                    ):
                        await event_queue.put(("graph", update))
                await event_queue.put(("graph_end", None))
            except Exception as exc:
                await event_queue.put(("graph_error", exc))

        pump_task = asyncio.create_task(_pump_graph())
        try:
            while True:
                kind, item = await event_queue.get()
                if kind == "llm":
                    last_percent = max(last_percent, int(item.get("percent") or last_percent))
                    yield item
                    continue
                if kind == "graph_error":
                    raise item
                if kind == "graph_end":
                    break

                update = item
                now_mono = time.monotonic()
                logger.info(
                    "[GEN-TRACE] graph update nodes=%s dt_node=%.2fs dt_total=%.2fs",
                    list(update.keys()),
                    now_mono - t_last_node,
                    now_mono - t_stream_start,
                )
                t_last_node = now_mono
                if "__interrupt__" in update:
                    interrupt_val = update["__interrupt__"][0]
                    payload = getattr(interrupt_val, "value", interrupt_val)
                    stage_name = payload.get("stage") if isinstance(payload, dict) else ""
                    yield {
                        "type": "hitl_required",
                        "thread_id": state.get("thread_id"),
                        "percent": 86 if stage_name == "verification_failed" else 68,
                        "message": (
                            "Low ATS score or verification check failed — review options (different template, different GitHub repo, or new prompt)."
                            if stage_name == "verification_failed"
                            else "Sample LaTeX resume generated — review the sample resume, JD match evals, and approve or refine."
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
                        step_pct = int(step_dict.get("percent") or last_percent)
                        if step_pct < last_percent:
                            step_dict["percent"] = last_percent
                        else:
                            last_percent = step_pct
                        yield step_dict
                    state.update(values)
        finally:
            if not pump_task.done():
                pump_task.cancel()
                try:
                    await pump_task
                except asyncio.CancelledError:
                    pass

    result = _jd_result_from_state(state, pop_pdf=True)
    yield {
        "type": "done",
        "resume_id": state.get("resume_id"),
        "thread_id": state.get("thread_id"),
        "langsmith_run_id": state.get("langsmith_run_id"),
        "review_score": result.review_score,
        "ats_score": (result.review or {}).get("ats_score", result.review_score),
        "jd_match_score": (result.review or {}).get("similarity_score", result.review_score),
        "page_count": (result.review or {}).get("page_count") or state.get("page_count"),
        "evals": result.evals,
        "can_open_in_editor": result.can_open_in_editor,
        "template_key": result.template_key,
        "template_selection_mode": result.template_selection_mode,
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
    sync_selected_to_supermemory: bool = False,
    template_dir: Optional[Path | str] = None,
) -> AsyncGenerator[dict, None]:
    """Stream progress updates while the new multi-agent LangGraph runs."""
    configure_langsmith_env(settings)
    if (
        sync_selected_to_supermemory
        and selected_github_repos
        and not (os.environ.get("PYTEST_CURRENT_TEST") and httpx.AsyncClient is _REAL_HTTPX_ASYNC_CLIENT)
    ):
        try:
            await sync_selected_repos_to_memory(user_id, selected_github_repos)
        except Exception as exc:
            logger.warning("Selected repo SuperMemory sync skipped: %s", exc)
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
        template_dir=str(template_dir) if template_dir else None,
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


def _infer_placeholder_template(template_latex: str) -> str:
    """When deterministic fill receives an Overleaf template without {{PLACEHOLDER}} tokens,
    fall back to the closest compatible self-contained placeholder template."""
    if "{{NAME}}" in template_latex:
        return template_latex
    low = template_latex[:1500].lower()
    if any(tok in low for tok in ("academic", "mathptmx", "harvard", "curriculum", "publication")):
        return get_template("classic")
    if any(tok in low for tok in ("multicol", "paracol", "altacv", "twentysecond", "hipster", "sidebar")):
        return get_template("compact")
    if any(tok in low for tok in ("xcolor", "modern", "minimal", "developer")):
        return get_template("modern")
    return get_template(get_compatible_core_template_key("executive"))


def _deterministic_fill(template_latex: str, profile: dict, job_role: str, company: str) -> str:
    """Fill the fixed LaTeX layout with verified profile data."""
    _ = (job_role, company)
    template_latex = _infer_placeholder_template(template_latex)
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
