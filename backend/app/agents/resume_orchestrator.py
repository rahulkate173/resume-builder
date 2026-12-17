"""
backend/app/agents/resume_orchestrator.py
LangGraph Resume Generation & LLMOps Orchestrator matching the target architecture:

  1. input_and_profile_validation  --(NEEDS_PROFILE_SYNC)--> END
                                   --(READY)--> jd_requirement_analyzer
  2. Parallel fan-out:
       jd_requirement_analyzer --> company_context_researcher --\
       jd_requirement_analyzer --> supermemory_retriever -------+--> project_relevance_ranker
  3. Grounding, Planning & Generation:
       project_relevance_ranker -> evidence_and_claim_validator
       -> resume_planner_and_section_selector -> llm_router_and_prompt_manager
       -> resume_content_writer
  4. Independent Verification, Rendering, Layout & ATS Checks:
       resume_content_writer -> independent_factual_verifier
       -> template_renderer_and_latex_builder -> pdf_compiler_and_text_extractor
       -> one_page_and_layout_validator -> ats_compatibility_verifier
       -> revision_controller --(loop back)--> project_relevance_ranker | resume_content_writer
                              --(proceed)--> llmops_telemetry_and_evaluation
  5. Export & HITL Preview Loop:
       llmops_telemetry_and_evaluation -> versioning_and_export_service
       -> resume_preview_and_approval --(edit loop)--> project_relevance_ranker | resume_content_writer
                                      --(approve/abort)--> END
"""

from __future__ import annotations

import base64
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from app.agents import jd_resume_pipeline, verifier_agent
from app.agents.ingestion_orchestrator import normalize_tech_stack, redact_tokens
from app.core.config import get_settings
from app.core.database import get_db
from app.core.langsmith import build_langgraph_trace_config, configure_langsmith_env, load_resume_skills_md, traceable
from app.services.ats_mcp_service import evaluate_resume_with_ats_mcp, extract_plain_text_from_latex
from app.services.latex_templates import get_template, get_template_names, is_overleaf_template, is_valid_template
from app.services.template_loader import (
    is_custom_template_key,
    read_loaded_template_tex,
    use_user_template,
)
from app.services.pdf_service import compile_latex_to_pdf, get_pdf_page_count, validate_latex
from app.services.resume_parser_service import extract_pdf_text_and_links
from app.services.secrets_service import (
    has_effective_supermemory,
    use_agent_name,
    use_user_gemini_context,
    use_user_groq_context,
    use_user_supermemory_context,
)
from app.services.supermemory_service import search_relevant_repos

logger = logging.getLogger(__name__)

_TOKEN_EST_DIVISOR = 4
_METRIC_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?(?:%|x|\+|k|m|ms|s)\b", re.IGNORECASE)


def _merge_dicts(left: Optional[dict[str, Any]], right: Optional[dict[str, Any]]) -> dict[str, Any]:
    merged = dict(left or {})
    if right:
        merged.update(right)
    return merged


def _sanitize_orchestrator_io(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k in {"pdf_bytes", "pdf_base64", "raw_pdf", "client_cls", "supermemory_client_cls"}:
                if isinstance(v, (bytes, bytearray, str)):
                    out[f"{k}_size"] = len(v)
                continue
            out[k] = _sanitize_orchestrator_io(v)
        return out
    if isinstance(value, list):
        return [_sanitize_orchestrator_io(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return f"<bytes len={len(value)}>"
    if isinstance(value, str):
        return redact_tokens(value)
    return value


# ── Pydantic Data Contracts ───────────────────────────────────────────────────

class ProfileValidationResult(BaseModel):
    status: Literal["READY", "NEEDS_PROFILE_SYNC"] = "READY"
    needs_profile_sync: bool = False
    canonical_project_count: int = 0
    profile_present: bool = False
    stale: bool = False
    sync_reasons: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)


class StructuredRequirements(BaseModel):
    role: str = ""
    must_have_skills: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    seniority: str = "mid"
    domain: str = "software_engineering"
    ats_keywords: list[str] = Field(default_factory=list)
    core_responsibilities: list[str] = Field(default_factory=list)
    role_summary: str = ""


class LLMOpsTelemetry(BaseModel):
    latency_ms_by_stage: dict[str, float] = Field(default_factory=dict)
    total_latency_ms: float = 0.0
    token_usage: dict[str, int] = Field(default_factory=dict)
    retrieval_recall: float = 0.0
    grounding_score: float = 1.0
    ats_score: int = 0
    jd_match_score: int = 0
    page_count: Optional[int] = None
    revision_count: int = 0
    hitl_rounds: int = 0
    pass_evals: bool = False


class ResumeOrchestratorState(TypedDict, total=False):
    # API Inputs
    user_id: str
    role: str
    company: str
    url: Optional[str]
    jd: str
    template: str
    thread_id: str
    enable_hitl: bool
    hitl_approved: bool
    require_profile_sync_check: bool
    stale_after_days: int
    max_projects: int
    max_revisions: int
    human_feedback: str
    user_prompt: str
    # Optional test/inline overrides
    profile: dict[str, Any]
    selected_github_repos: Optional[list[dict[str, Any]]]
    selected_profile_projects: Optional[list[dict[str, Any]]]
    selected_experience: Optional[list[dict[str, Any]]]
    selected_skills: Optional[list[str]]
    selected_languages: Optional[list[str]]
    verified_company_info: Optional[str]
    search_different_repos: bool
    repo_search_query: Optional[str]
    supermemory_client_cls: Any

    # Stage 1: Profile validation
    status: str
    needs_profile_sync: bool
    profile_validation: dict[str, Any]
    canonical_projects: list[dict[str, Any]]

    # Stage 2 & 3: Requirements + Parallel Context & SuperMemory
    structured_requirements: dict[str, Any]
    company_context: dict[str, Any]
    retrieved_candidates: list[dict[str, Any]]
    retrieval_recall: float
    retrieval_status: str

    # Stage 4-6: Ranking, Evidence Pack, Planner & Prompt Manager
    ranked_projects: list[dict[str, Any]]
    selection_rationale: list[str]
    grounded_evidence_pack: dict[str, Any]
    template_key: str
    template_selection_mode: str
    template_rationale: str
    resume_plan: dict[str, Any]
    llm_routing_policy: dict[str, Any]

    # Stage 7-11: Writer, Independent Verifier, Renderer, PDF, Layout, ATS
    latex_source: str
    draft_summary: str
    factuality_passed: bool
    grounding_score: float
    unsupported_claim_findings: list[str]
    latex_valid: bool
    pdf_success: bool
    pdf_size_bytes: int
    page_count: Optional[int]
    pdf_text: str
    pdf_error: str
    layout_passed: bool
    layout_issues: list[str]
    ats_review: dict[str, Any]
    ats_passed: bool

    # Stage 12-14: Revision Controller, Telemetry, Export, HITL
    revision_count: int
    revision_feedback: str
    revision_route_target: str
    hitl_route_target: str
    hitl_rounds: int
    hitl_aborted: bool
    resume_id: Optional[str]
    resume_version: int
    telemetry: dict[str, Any]
    evals: dict[str, Any]
    stage_timings_ms: Annotated[dict[str, float], _merge_dicts]
    token_usage: Annotated[dict[str, int], _merge_dicts]


# ── Deterministic Requirement & Claim Helpers ─────────────────────────────────

_COMMON_SKILL_PATTERNS: tuple[str, ...] = (
    "Python", "TypeScript", "JavaScript", "Java", "Go", "Rust", "C++", "SQL",
    "FastAPI", "Django", "Flask", "React", "Next.js", "Node.js", "PostgreSQL",
    "MongoDB", "Redis", "Docker", "Kubernetes", "AWS", "GCP", "Azure",
    "LangGraph", "LangChain", "PyTorch", "TensorFlow", "GraphQL", "Kafka",
    "Microservices", "CI/CD", "Terraform", "REST", "gRPC", "Git", "Linux",
)


def parse_structured_requirements(role: str, jd: str) -> StructuredRequirements:
    """Parse JD and role into StructuredRequirements cleanly & deterministically."""
    text = str(jd or "")
    role_clean = str(role or "").strip()
    lower = text.lower()
    found_skills: list[str] = []
    for skill in _COMMON_SKILL_PATTERNS:
        pattern = rf"(?i)(?<![a-z0-9]){re.escape(skill.lower())}(?![a-z0-9])"
        if re.search(pattern, text):
            found_skills.append(skill)
    found_skills = normalize_tech_stack(found_skills)

    # Split must-have vs nice-to-have heuristically by section cues
    preferred_block = ""
    pref_match = re.search(
        r"(?is)(?:nice\s+to\s+have|preferred|bonus|plus)\s*:?\s*(.+?)(?:\n\n|$)",
        text,
    )
    if pref_match:
        preferred_block = pref_match.group(1).lower()

    must_have: list[str] = []
    nice_to_have: list[str] = []
    for skill in found_skills:
        if preferred_block and skill.lower() in preferred_block and skill.lower() not in text.lower().replace(preferred_block, ""):
            nice_to_have.append(skill)
        else:
            must_have.append(skill)

    # Seniority detection
    seniority = "mid"
    combined_title = f"{role_clean} {text[:400]}".lower()
    if any(k in combined_title for k in ("staff", "principal", "lead", "architect")):
        seniority = "staff+"
    elif any(k in combined_title for k in ("senior", "sr.", "sr ")):
        seniority = "senior"
    elif any(k in combined_title for k in ("junior", "intern", "entry", "new grad")):
        seniority = "junior"

    # Domain detection
    domain = "software_engineering"
    if any(k in lower for k in ("llm", "agent", "rag", "ml", "machine learning", "ai ")):
        domain = "ai_ml"
    elif any(k in lower for k in ("frontend", "ui", "react", "css", "accessibility")):
        domain = "frontend"
    elif any(k in lower for k in ("backend", "distributed", "api", "database", "kubernetes")):
        domain = "backend_distributed"

    responsibilities = [
        line.strip("-* ").strip()
        for line in text.splitlines()
        if line.strip() and len(line.strip()) > 18
    ][:6]

    raw_terms = re.findall(r"[A-Za-z][A-Za-z0-9.+#/-]{2,24}", f"{role_clean} {text}")
    stop = {"and", "the", "with", "for", "that", "this", "from", "have", "must", "nice", "need", "experience", "engineers", "engineer"}
    extra_keywords = [t for t in raw_terms if t.lower() not in stop][:16]
    keywords = list(dict.fromkeys(must_have + nice_to_have + extra_keywords))
    return StructuredRequirements(
        role=role_clean,
        must_have_skills=must_have[:12],
        nice_to_have_skills=nice_to_have[:8],
        seniority=seniority,
        domain=domain,
        ats_keywords=keywords[:20],
        core_responsibilities=responsibilities,
        role_summary=f"{role_clean} ({seniority}, {domain}) requiring {', '.join(must_have[:6]) or 'core engineering skills'}.",
    )


def _audit_draft_factuality(
    latex_source: str,
    grounded_evidence_pack: dict[str, Any],
) -> tuple[bool, float, list[str]]:
    """
    Cross-check generated LaTeX claims against retrieved evidence & canonical records.
    Flags metrics, named projects, or explicit ungrounded percentages absent from evidence.
    """
    plain = extract_plain_text_from_latex(latex_source or "")
    corpus_parts: list[str] = []
    for proj in grounded_evidence_pack.get("projects") or []:
        corpus_parts.extend([
            str(proj.get("name") or ""),
            str(proj.get("summary") or ""),
            " ".join(str(b) for b in (proj.get("bullets") or [])),
            " ".join(str(t) for t in (proj.get("tech_stack") or [])),
            " ".join(str(m) for m in (proj.get("verified_metrics") or [])),
        ])
    for exp in grounded_evidence_pack.get("experience") or []:
        corpus_parts.extend([
            str(exp.get("company") or ""),
            str(exp.get("role") or ""),
            str(exp.get("duration") or ""),
            " ".join(str(b) for b in (exp.get("bullets") or [])),
        ])
    corpus_parts.extend(str(s) for s in (grounded_evidence_pack.get("skills") or []))
    corpus = "\n".join(corpus_parts).lower()

    findings: list[str] = []
    # 1. Verify numeric impact metrics in body text trace back to evidence
    # Exclude contact/header/dates (years like 2024, 2025) and check impact metrics like 99%, 10x, 50ms
    draft_metrics = {m.group(0).lower() for m in _METRIC_TOKEN_RE.finditer(plain)}
    evidence_metrics = {m.group(0).lower() for m in _METRIC_TOKEN_RE.finditer(corpus)}
    ungrounded_metrics = sorted(
        m for m in draft_metrics
        if m not in evidence_metrics and not re.match(r"^(19|20)\d{2}$", m)
    )
    if ungrounded_metrics:
        findings.append(
            f"Ungrounded metrics not found in retrieved evidence: {', '.join(ungrounded_metrics[:5])}"
        )

    # 2. Check selected project presence (at least one grounded project referenced if projects were provided)
    allowed_names = [
        str(p.get("name") or "").strip()
        for p in (grounded_evidence_pack.get("projects") or [])
        if str(p.get("name") or "").strip()
    ]
    if allowed_names and plain.strip():
        matched_projects = sum(
            1 for n in allowed_names
            if re.sub(r"[^a-z0-9]", "", n.lower()) in re.sub(r"[^a-z0-9]", "", plain.lower())
        )
        if matched_projects == 0:
            findings.append("Generated resume omitted all selected grounded projects.")

    total_checks = max(1, len(draft_metrics) + (1 if allowed_names else 0))
    penalty = min(1.0, len(findings) * 0.25 + len(ungrounded_metrics) * 0.15)
    grounding_score = round(max(0.0, 1.0 - penalty), 3)
    return len(findings) == 0, grounding_score, findings


# ── Graph Nodes ───────────────────────────────────────────────────────────────

@traceable(
    name="orchestrator_input_and_profile_validation",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _input_and_profile_validation_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    user_id = state["user_id"]

    profile = dict(state.get("profile") or await db.profiles.find_one({"user_id": user_id}) or {})
    profile.pop("_id", None)
    profile_present = bool(profile and (profile.get("full_name") or profile.get("email") or profile.get("skills") or profile.get("experience") or profile.get("projects")))

    canonical_cursor = db.canonical_projects.find({"user_id": user_id})
    canonical_docs = await canonical_cursor.to_list(length=50)
    for d in canonical_docs:
        d.pop("_id", None)

    synced_fallback = profile.get("github_synced_repos") or []
    profile_projects = profile.get("projects") or []
    experience = profile.get("experience") or []
    indexed_project_count = len(canonical_docs) + (0 if canonical_docs else len(synced_fallback))
    has_any_evidence = bool(
        indexed_project_count > 0
        or len(profile_projects) > 0
        or len(experience) > 0
        or state.get("selected_github_repos")
        or state.get("selected_profile_projects")
    )

    sync_reasons: list[str] = []
    missing_fields: list[str] = []
    stale = False
    stale_days = int(state.get("stale_after_days", 30))
    last_ing = profile.get("last_ingestion_at")
    if isinstance(last_ing, str) and last_ing.strip():
        try:
            dt = datetime.fromisoformat(last_ing.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - dt.astimezone(timezone.utc) > timedelta(days=stale_days):
                stale = True
                sync_reasons.append(f"Canonical project index is older than {stale_days} days.")
        except ValueError:
            pass

    if not profile_present:
        missing_fields.append("profile")
        sync_reasons.append("User profile is empty or incomplete.")
    if not canonical_docs and not synced_fallback and not profile_projects:
        missing_fields.append("canonical_projects")
        sync_reasons.append("No indexed canonical projects or GitHub repos found; profile sync required.")

    enforce_check = bool(state.get("require_profile_sync_check", True))
    needs_sync = bool(enforce_check and (not has_any_evidence or (stale and not canonical_docs)))

    validation = ProfileValidationResult(
        status="NEEDS_PROFILE_SYNC" if needs_sync else "READY",
        needs_profile_sync=needs_sync,
        canonical_project_count=len(canonical_docs) or len(synced_fallback),
        profile_present=profile_present,
        stale=stale,
        sync_reasons=sync_reasons,
        missing_fields=missing_fields,
    ).model_dump()

    timings = {"input_and_profile_validation": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "profile": profile,
        "canonical_projects": canonical_docs,
        "status": validation["status"],
        "needs_profile_sync": needs_sync,
        "profile_validation": validation,
        "stage_timings_ms": timings,
    }


def _route_after_profile_validation(state: ResumeOrchestratorState) -> str:
    return "needs_profile_sync" if state.get("needs_profile_sync") else "jd_requirement_analyzer"


@traceable(
    name="orchestrator_jd_requirement_analyzer",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _jd_requirement_analyzer_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    reqs = parse_structured_requirements(state.get("role", ""), state.get("jd", ""))
    req_dict = reqs.model_dump()
    timings = {"jd_requirement_analyzer": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "structured_requirements": req_dict,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_company_context_researcher",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _company_context_researcher_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    preverified = (state.get("verified_company_info") or "").strip()
    if preverified:
        ctx = {
            "source": "preverified",
            "raw_context": preverified,
            "domain_priorities": (state.get("structured_requirements") or {}).get("must_have_skills", [])[:6],
            "phrasing_conventions": "quantified impact, production ownership, concise bullets",
        }
    else:
        raw_context = await jd_resume_pipeline._web_search_agent(
            state.get("role", ""),
            state.get("company", ""),
            state.get("jd", ""),
            company_url=state.get("url"),
        )
        ctx = {
            "source": "tavily" if get_settings().has_tavily else "heuristic",
            "raw_context": str(raw_context or ""),
            "domain_priorities": (state.get("structured_requirements") or {}).get("must_have_skills", [])[:6],
            "phrasing_conventions": "metrics-driven engineering, scalable systems",
        }
    timings = {"company_context_researcher": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "company_context": ctx,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_supermemory_retriever",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _supermemory_retriever_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    user_id = state["user_id"]
    reqs = state.get("structured_requirements") or {}
    query_parts = [
        state.get("role", ""),
        " ".join(reqs.get("must_have_skills") or []),
        " ".join(reqs.get("ats_keywords") or [])[:250],
        str(state.get("repo_search_query") or ""),
    ]
    query = " ".join(p for p in query_parts if p).strip()

    candidates: list[dict[str, Any]] = []
    status = "empty"
    sm_client_cls = state.get("supermemory_client_cls")

    async with use_user_supermemory_context(user_id):
        if has_effective_supermemory():
            hits = await search_relevant_repos(
                user_id,
                query,
                limit=8,
                client_cls=sm_client_cls,
            )
            for h in hits:
                if isinstance(h, dict):
                    h.setdefault("retrieval_source", "supermemory")
                    candidates.append(h)
            if candidates:
                status = "supermemory_ok"

    # Merge with Canonical Project Records & Profile repos so SuperMemory outages never zero out recall
    seen_names = {
        str(c.get("full_name") or c.get("name") or "").strip().lower()
        for c in candidates
    }
    for rec in state.get("canonical_projects") or []:
        key = str(rec.get("full_name") or rec.get("name") or "").strip().lower()
        if not key or key in seen_names:
            continue
        seen_names.add(key)
        candidates.append(
            {
                "name": rec.get("name", ""),
                "full_name": rec.get("full_name", ""),
                "url": rec.get("repo_url", ""),
                "description": rec.get("problem_solved", ""),
                "context_summary": rec.get("impact_summary", ""),
                "summary": rec.get("impact_summary", ""),
                "language": (rec.get("tech_stack") or [""])[0],
                "topics": (rec.get("tech_stack") or [])[:8],
                "bullets": rec.get("evidence_bullets") or [],
                "verified_metrics": rec.get("verified_metrics") or [],
                "stars": rec.get("stars", 0),
                "score": 0.45,
                "retrieval_source": "canonical_db",
            }
        )
        if status == "empty":
            status = "canonical_db_fallback"

    if not candidates:
        profile = state.get("profile") or {}
        for r in (profile.get("github_synced_repos") or []) + (profile.get("projects") or []):
            if not isinstance(r, dict):
                continue
            key = str(r.get("full_name") or r.get("name") or "").strip().lower()
            if not key or key in seen_names:
                continue
            seen_names.add(key)
            copy_r = dict(r)
            copy_r.setdefault("retrieval_source", "profile_cache")
            candidates.append(copy_r)
            if status == "empty":
                status = "profile_fallback"

    total_available = max(1, len(state.get("canonical_projects") or []) or len(candidates))
    recall = round(min(1.0, len(candidates) / total_available), 3) if candidates else 0.0
    timings = {"supermemory_retriever": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "retrieved_candidates": candidates,
        "retrieval_recall": recall,
        "retrieval_status": status,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_project_relevance_ranker",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _project_relevance_ranker_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    max_projects = int(state.get("max_projects", 2))
    reqs = state.get("structured_requirements") or {}
    keywords = set(k.lower() for k in (reqs.get("must_have_skills") or []) + (reqs.get("ats_keywords") or []))

    # User-specified selections take top priority unless user asked to search different repos
    explicit = list(state.get("selected_github_repos") or [])
    pool = explicit if (explicit and not state.get("search_different_repos")) else list(state.get("retrieved_candidates") or [])

    jd_summary_text = "\n".join(
        part
        for part in [
            state.get("role", ""),
            reqs.get("role_summary", ""),
            " ".join(reqs.get("must_have_skills") or []),
            " ".join(reqs.get("ats_keywords") or []),
            (state.get("company_context") or {}).get("raw_context", ""),
            state.get("human_feedback", ""),
            state.get("user_prompt", ""),
            state.get("jd", ""),
        ]
        if part
    )
    ranked = jd_resume_pipeline.rerank_repo_candidates(
        pool,
        jd_summary_text,
        top_k=max(1, max_projects),
    ) if max_projects > 0 else []

    rationale: list[str] = []
    for proj in ranked:
        blob = f"{proj.get('name', '')} {proj.get('language', '')} {' '.join(proj.get('topics') or [])} {proj.get('summary', '')}".lower()
        matched = sorted(k for k in keywords if k in blob)[:5]
        rationale.append(
            f"Selected '{proj.get('name', 'Project')}' (source={proj.get('retrieval_source', 'github')}; matched: {', '.join(matched) or 'domain relevance'})."
        )

    timings = {"project_relevance_ranker": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "ranked_projects": ranked,
        "selection_rationale": rationale,
        "search_different_repos": False,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_evidence_and_claim_validator",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _evidence_and_claim_validator_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    profile = state.get("profile") or {}
    projects_pack: list[dict[str, Any]] = []
    for p in state.get("ranked_projects") or []:
        if not isinstance(p, dict):
            continue
        projects_pack.append(
            {
                "name": p.get("name", ""),
                "full_name": p.get("full_name", ""),
                "tech_stack": normalize_tech_stack([p.get("language", "")] + list(p.get("topics") or [])),
                "summary": redact_tokens(p.get("summary") or p.get("context_summary") or p.get("description") or ""),
                "bullets": list(p.get("bullets") or []),
                "verified_metrics": list(p.get("verified_metrics") or []),
                "url": p.get("url", ""),
            }
        )
    for pp in (state.get("selected_profile_projects") if state.get("selected_profile_projects") is not None else profile.get("projects") or [])[:4]:
        if isinstance(pp, dict) and pp.get("name"):
            projects_pack.append(
                {
                    "name": pp.get("name", ""),
                    "tech_stack": pp.get("tech_stack", ""),
                    "summary": pp.get("description", ""),
                    "bullets": list(pp.get("bullets") or []),
                    "verified_metrics": [],
                    "url": pp.get("link", ""),
                }
            )

    experience = state.get("selected_experience") if state.get("selected_experience") is not None else (profile.get("experience") or [])
    skills = state.get("selected_skills") if state.get("selected_skills") is not None else (profile.get("skills") or [])

    pack = {
        "projects": projects_pack,
        "experience": experience,
        "skills": list(skills),
        "education": profile.get("education") or [],
        "certifications": profile.get("certifications") or [],
    }
    timings = {"evidence_and_claim_validator": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "grounded_evidence_pack": pack,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_resume_planner_and_section_selector",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _resume_planner_and_section_selector_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    requested = (state.get("template") or "auto").strip().lower()
    if requested == "auto" or (not is_custom_template_key(requested) and not is_valid_template(requested)):
        tpl_key, tpl_rationale = jd_resume_pipeline.select_jd_template_auto(
            state.get("role", ""),
            state.get("company", ""),
            state.get("jd", ""),
            state.get("profile") or {},
        )
        mode = "auto_select"
    else:
        tpl_key = requested
        tpl_rationale = f"User selected '{requested}' template."
        mode = "user_select"

    plan = {
        "template_key": tpl_key,
        "target_pages": 1,
        "max_projects": int(state.get("max_projects", 2)),
        "max_bullets_per_role": 3,
        "max_bullets_per_project": 2,
        "section_order": ["Summary", "Experience", "Projects", "Skills", "Education"],
    }
    timings = {"resume_planner_and_section_selector": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "template_key": tpl_key,
        "template_selection_mode": mode,
        "template_rationale": tpl_rationale,
        "resume_plan": plan,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_llm_router_and_prompt_manager",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _llm_router_and_prompt_manager_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    reqs = state.get("structured_requirements") or {}
    feedback_parts = [
        state.get("human_feedback", ""),
        state.get("revision_feedback", ""),
        f"Unsupported claims to remove: {'; '.join(state.get('unsupported_claim_findings') or [])}" if state.get("unsupported_claim_findings") else "",
    ]
    combined_feedback = "\n".join(p.strip() for p in feedback_parts if p and p.strip())
    policy = {
        "writer_model": "gemini-primary",
        "verifier_model": "groq-mcp",
        "strict_one_page": True,
        "zero_fabrication": True,
        "must_have_keywords": reqs.get("must_have_skills") or [],
        "combined_feedback": combined_feedback,
    }
    timings = {"llm_router_and_prompt_manager": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "llm_routing_policy": policy,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_resume_content_writer",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _resume_content_writer_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    user_id = state["user_id"]
    profile = state.get("profile") or {}
    reqs = state.get("structured_requirements") or {}
    policy = state.get("llm_routing_policy") or {}
    summary = reqs.get("role_summary") or f"Target Role: {state.get('role', '')}"
    pack = state.get("grounded_evidence_pack") or {}

    feedback_chunks = [
        str(state.get("human_feedback") or "").strip(),
        str(state.get("revision_feedback") or "").strip(),
        str(policy.get("combined_feedback") or "").strip(),
    ]
    if state.get("unsupported_claim_findings"):
        feedback_chunks.append(
            "Remove ungrounded claims: " + "; ".join(state["unsupported_claim_findings"])
        )
    effective_feedback = "\n".join(dict.fromkeys(c for c in feedback_chunks if c))
    requested_tpl = (state.get("template") or "").strip().lower()
    effective_tpl = (
        requested_tpl
        if requested_tpl
        and requested_tpl != "auto"
        and (is_custom_template_key(requested_tpl) or is_valid_template(requested_tpl))
        else state.get("template_key", "classic")
    )

    filtered_profile = dict(profile)
    if pack.get("experience") is not None:
        filtered_profile["experience"] = pack["experience"]
    if pack.get("skills") is not None:
        filtered_profile["skills"] = pack["skills"]
    if state.get("selected_profile_projects") is not None:
        filtered_profile["projects"] = state["selected_profile_projects"]
    if state.get("selected_languages") is not None:
        filtered_profile["languages"] = state["selected_languages"]

    rich_summary = (
        f"{summary}\n"
        f"Must-have skills: {', '.join(reqs.get('must_have_skills') or [])}\n"
        f"ATS keywords: {', '.join(reqs.get('ats_keywords') or [])}\n"
        f"Job description: {str(state.get('jd', ''))[:1200]}"
    ).strip()
    if is_custom_template_key(effective_tpl) or is_overleaf_template(effective_tpl):
        async with use_user_template(effective_tpl, user_id) as temp_dir:
            template_latex = read_loaded_template_tex(temp_dir) or str(get_template(effective_tpl))
            async with use_user_gemini_context(user_id):
                with use_agent_name("resume_content_writer"):
                    latex_source = await jd_resume_pipeline._resume_generate_agent(
                        job_role=state.get("role", ""),
                        company=state.get("company", ""),
                        summary=rich_summary,
                        profile=filtered_profile,
                        github_repos=state.get("ranked_projects") or [],
                        template_latex=template_latex,
                        feedback=effective_feedback,
                        max_projects=int(state.get("max_projects", 2)),
                        skills_md=load_resume_skills_md(),
                        company_info=(state.get("company_context") or {}).get("raw_context", ""),
                        user_prompt=state.get("user_prompt", ""),
                        human_feedback=str(state.get("human_feedback") or ""),
                        template_key=effective_tpl,
                    )
    else:
        template_latex = str(get_template(effective_tpl))
        async with use_user_gemini_context(user_id):
            with use_agent_name("resume_content_writer"):
                latex_source = await jd_resume_pipeline._resume_generate_agent(
                    job_role=state.get("role", ""),
                    company=state.get("company", ""),
                    summary=rich_summary,
                    profile=filtered_profile,
                    github_repos=state.get("ranked_projects") or [],
                    template_latex=template_latex,
                    feedback=effective_feedback,
                    max_projects=int(state.get("max_projects", 2)),
                    skills_md=load_resume_skills_md(),
                    company_info=(state.get("company_context") or {}).get("raw_context", ""),
                    user_prompt=state.get("user_prompt", ""),
                    human_feedback=str(state.get("human_feedback") or ""),
                    template_key=effective_tpl,
                )

    prompt_tokens = max(1, len((state.get("jd", "") + summary).split()) * 2)
    completion_tokens = max(1, len(latex_source) // _TOKEN_EST_DIVISOR)
    existing_tok = state.get("token_usage") or {}
    timings = {"resume_content_writer": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "draft_summary": summary,
        "latex_source": latex_source,
        "template_key": effective_tpl,
        "token_usage": {
            "prompt_tokens": int(existing_tok.get("prompt_tokens", 0)) + prompt_tokens,
            "completion_tokens": int(existing_tok.get("completion_tokens", 0)) + completion_tokens,
            "total_tokens": int(existing_tok.get("total_tokens", 0)) + prompt_tokens + completion_tokens,
        },
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_independent_factual_verifier",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _independent_factual_verifier_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    passed, score, findings = _audit_draft_factuality(
        state.get("latex_source", ""),
        state.get("grounded_evidence_pack") or {},
    )
    timings = {"independent_factual_verifier": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "factuality_passed": passed,
        "grounding_score": score,
        "unsupported_claim_findings": findings,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_template_renderer_and_latex_builder",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _template_renderer_and_latex_builder_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    latex = jd_resume_pipeline._strip_fences(state.get("latex_source", ""))
    if not latex.strip():
        latex = str(get_template(state.get("template_key", "classic")))
    is_valid, _err = validate_latex(latex)
    timings = {"template_renderer_and_latex_builder": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "latex_source": latex,
        "latex_valid": bool(is_valid),
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_pdf_compiler_and_text_extractor",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _pdf_compiler_and_text_extractor_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    latex = state.get("latex_source", "")
    pdf_success, pdf_bytes, pdf_error = await compile_latex_to_pdf(latex)
    thread_id = state.get("thread_id")
    jd_resume_pipeline._store_thread_pdf_bytes(thread_id, pdf_bytes)
    page_count = get_pdf_page_count(pdf_bytes) if pdf_success and pdf_bytes else None

    extracted_text = ""
    if pdf_success and pdf_bytes:
        try:
            extracted_text, _ = extract_pdf_text_and_links(pdf_bytes)
        except Exception:
            extracted_text = extract_plain_text_from_latex(latex)
    if not extracted_text:
        extracted_text = extract_plain_text_from_latex(latex)

    timings = {"pdf_compiler_and_text_extractor": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "pdf_success": bool(pdf_success),
        "pdf_size_bytes": len(pdf_bytes) if pdf_bytes else 0,
        "page_count": page_count,
        "pdf_text": extracted_text,
        "pdf_error": pdf_error or "",
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_one_page_and_layout_validator",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _one_page_and_layout_validator_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    page_count = state.get("page_count")
    issues: list[str] = []
    if not state.get("pdf_success"):
        issues.append(state.get("pdf_error") or "PDF compilation failed.")
    if page_count is not None and page_count > 1:
        issues.append(
            f"Resume compiled to {page_count} pages; tighten bullets and spacing to fit strictly on 1 page"
        )
    timings = {"one_page_and_layout_validator": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "layout_passed": len(issues) == 0,
        "layout_issues": issues,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_ats_compatibility_verifier",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _ats_compatibility_verifier_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    user_id = state["user_id"]
    pdf_bytes = jd_resume_pipeline._get_thread_pdf_bytes(state.get("thread_id"))
    cached_ok = bool(state.get("pdf_success"))
    cached_err = state.get("pdf_error", "")

    async def _cached_compile(_latex: str):
        return cached_ok, pdf_bytes, cached_err

    async with use_user_groq_context(user_id):
        with use_agent_name("ats_compatibility_verifier"):
            review, _pdf_ok, _pdf_b, _pdf_err = await verifier_agent.verify_resume_with_groq_agent(
                latex_source=state.get("latex_source", ""),
                job_description=state.get("jd", ""),
                summary=state.get("draft_summary", ""),
                profile=state.get("profile") or {},
                user_id=user_id,
                job_role=state.get("role", ""),
                company=state.get("company", ""),
                template_key=state.get("template_key", "classic"),
                compile_fn=_cached_compile,
                ats_eval_fn=evaluate_resume_with_ats_mcp,
            )

    timings = {"ats_compatibility_verifier": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "ats_review": review,
        "ats_passed": bool(review.get("passed")),
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_revision_controller",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _revision_controller_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    rev_count = int(state.get("revision_count") or 0) + 1
    max_revisions = max(1, int(state.get("max_revisions", 3)))

    factuality_ok = bool(state.get("factuality_passed", True))
    layout_ok = bool(state.get("layout_passed", True))
    ats_ok = bool(state.get("ats_passed", False))
    all_passed = factuality_ok and layout_ok and ats_ok

    feedback_items: list[str] = []
    feedback_items.extend(state.get("unsupported_claim_findings") or [])
    feedback_items.extend(state.get("layout_issues") or [])
    ats_review = state.get("ats_review") or {}
    if not ats_ok and ats_review.get("feedback"):
        feedback_items.append(str(ats_review["feedback"]))

    route = "proceed"
    target = "resume_content_writer"
    if not all_passed and rev_count < max_revisions:
        if any("omitted all selected grounded projects" in f.lower() for f in feedback_items):
            target = "project_relevance_ranker"
        route = target

    timings = {"revision_controller": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "revision_count": rev_count,
        "revision_feedback": " | ".join(feedback_items),
        "revision_route_target": route,
        "stage_timings_ms": timings,
    }


def _route_after_revision_controller(state: ResumeOrchestratorState) -> str:
    target = state.get("revision_route_target", "proceed")
    if target in ("project_relevance_ranker", "resume_content_writer"):
        return target
    return "llmops_telemetry_and_evaluation"


@traceable(
    name="orchestrator_llmops_telemetry_and_evaluation",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _llmops_telemetry_and_evaluation_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    timings = dict(state.get("stage_timings_ms") or {})
    timings["llmops_telemetry_and_evaluation"] = round((time.perf_counter() - t0) * 1000, 2)
    total_ms = round(sum(float(v) for v in timings.values()), 2)

    ats_review = state.get("ats_review") or {}
    evals = ats_review.get("evals") or verifier_agent.compute_resume_evals(
        latex_source=state.get("latex_source", ""),
        job_description=state.get("jd", ""),
        pdf_success=bool(state.get("pdf_success")),
        pdf_error=state.get("pdf_error", ""),
        ats_score=int(ats_review.get("ats_score") or 0),
        similarity_score=int(ats_review.get("similarity_score") or 0),
        page_count=state.get("page_count"),
        ats_issues=list(ats_review.get("issues") or []),
    )

    telemetry = LLMOpsTelemetry(
        latency_ms_by_stage=timings,
        total_latency_ms=total_ms,
        token_usage=dict(state.get("token_usage") or {}),
        retrieval_recall=float(state.get("retrieval_recall") or 0.0),
        grounding_score=float(state.get("grounding_score") or 1.0),
        ats_score=int(ats_review.get("ats_score") or 0),
        jd_match_score=int(ats_review.get("similarity_score") or 0),
        page_count=state.get("page_count"),
        revision_count=int(state.get("revision_count") or 0),
        hitl_rounds=int(state.get("hitl_rounds") or 0),
        pass_evals=bool(state.get("factuality_passed", True) and state.get("layout_passed", True) and state.get("ats_passed", False)),
    ).model_dump()

    return {
        "evals": evals,
        "telemetry": telemetry,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_versioning_and_export_service",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _versioning_and_export_service_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    user_id = state["user_id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    version = int(state.get("resume_version") or 0) + 1
    pdf_bytes = jd_resume_pipeline._get_thread_pdf_bytes(state.get("thread_id"))
    ats_review = state.get("ats_review") or {}

    doc = {
        "user_id": user_id,
        "title": f"{state.get('role', '')} @ {state.get('company', '')}",
        "job_role": state.get("role", ""),
        "company": state.get("company", ""),
        "job_description": str(state.get("jd", ""))[:2000],
        "template_key": state.get("template_key", "classic"),
        "template_selection_mode": state.get("template_selection_mode", "auto_select"),
        "template_rationale": state.get("template_rationale", ""),
        "latex_output": state.get("latex_source", ""),
        "pdf_base64": base64.b64encode(pdf_bytes).decode() if pdf_bytes else None,
        "page_count": state.get("page_count"),
        "verified": bool(ats_review.get("passed", False) and state.get("factuality_passed", True) and state.get("layout_passed", True)),
        "verification_score": int(ats_review.get("score") or 0),
        "verification_notes": str(ats_review.get("feedback") or ""),
        "ats_score": int(ats_review.get("ats_score") or 0),
        "jd_match_score": int(ats_review.get("similarity_score") or 0),
        "grounding_score": float(state.get("grounding_score") or 1.0),
        "selection_rationale": list(state.get("selection_rationale") or []),
        "telemetry": state.get("telemetry") or {},
        "evals": state.get("evals") or {},
        "version": version,
        "pipeline_type": "resume_orchestrator_v4",
        "created_at": now,
        "updated_at": now,
    }
    inserted = await db.resumes.insert_one(doc)
    timings = {"versioning_and_export_service": round((time.perf_counter() - t0) * 1000, 2)}
    return {
        "resume_id": str(inserted.inserted_id),
        "resume_version": version,
        "stage_timings_ms": timings,
    }


@traceable(
    name="orchestrator_resume_preview_and_approval",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def _resume_preview_and_approval_node(state: ResumeOrchestratorState) -> dict[str, Any]:
    t0 = time.perf_counter()
    if not state.get("enable_hitl", False) or state.get("hitl_approved", False):
        return {
            "status": "APPROVED",
            "hitl_route_target": "done",
            "stage_timings_ms": {"resume_preview_and_approval": round((time.perf_counter() - t0) * 1000, 2)},
        }

    ats_review = state.get("ats_review") or {}
    decision = interrupt(
        {
            "stage": "resume_preview_and_approval",
            "thread_id": state.get("thread_id", ""),
            "resume_id": state.get("resume_id"),
            "version": state.get("resume_version", 1),
            "selected_projects": state.get("ranked_projects") or [],
            "selection_rationale": state.get("selection_rationale") or [],
            "template_key": state.get("template_key", "classic"),
            "page_count": state.get("page_count"),
            "grounding_score": state.get("grounding_score", 1.0),
            "ats_score": ats_review.get("ats_score", 0),
            "jd_match_score": ats_review.get("similarity_score", 0),
            "unsupported_claim_findings": state.get("unsupported_claim_findings") or [],
            "layout_issues": state.get("layout_issues") or [],
            "telemetry": state.get("telemetry") or {},
        }
    )

    payload = decision if isinstance(decision, dict) else {"approved": bool(decision)}
    if payload.get("abort"):
        return {
            "status": "ABORTED",
            "hitl_aborted": True,
            "hitl_route_target": "done",
        }
    if payload.get("approved"):
        return {
            "status": "APPROVED",
            "hitl_approved": True,
            "hitl_route_target": "done",
        }

    # Edit / reject loop routes directly to project_relevance_ranker or resume_content_writer
    rounds = int(state.get("hitl_rounds") or 0) + 1
    updates: dict[str, Any] = {
        "status": "REVISION_REQUESTED",
        "hitl_approved": False,
        "hitl_rounds": rounds,
        "revision_count": 0,  # Fresh bounded budget for human-requested revision pass
        "human_feedback": str(payload.get("human_feedback") or ""),
        "user_prompt": str(payload.get("user_prompt") or state.get("user_prompt", "")),
    }
    target = str(payload.get("target") or "").strip().lower()
    changed_projects = (
        "selected_github_repos" in payload
        or "selected_profile_projects" in payload
        or bool(payload.get("search_different_repos"))
    )
    if "selected_github_repos" in payload:
        updates["selected_github_repos"] = payload["selected_github_repos"]
    if "selected_profile_projects" in payload:
        updates["selected_profile_projects"] = payload["selected_profile_projects"]
    if "search_different_repos" in payload:
        updates["search_different_repos"] = bool(payload["search_different_repos"])
    if "repo_search_query" in payload:
        updates["repo_search_query"] = payload["repo_search_query"]
    if "template" in payload or "template_key" in payload:
        updates["template"] = payload.get("template") or payload.get("template_key")
    if "selected_skills" in payload:
        updates["selected_skills"] = payload["selected_skills"]
    if "selected_experience" in payload:
        updates["selected_experience"] = payload["selected_experience"]

    route_target = "project_relevance_ranker" if (target == "ranker" or changed_projects) else "resume_content_writer"
    updates["hitl_route_target"] = route_target
    return updates


def _route_after_preview_approval(state: ResumeOrchestratorState) -> str:
    target = state.get("hitl_route_target", "done")
    if target == "project_relevance_ranker":
        return "project_relevance_ranker"
    if target == "resume_content_writer":
        return "resume_content_writer"
    return "done"


# ── Graph Builder & Public Runners ────────────────────────────────────────────

_orchestrator_checkpointer = MemorySaver()


def build_resume_orchestrator_graph(checkpointer: Any = None):
    """Compile the Resume Generation & LLMOps Orchestrator LangGraph."""
    workflow = StateGraph(ResumeOrchestratorState)

    workflow.add_node("input_and_profile_validation", _input_and_profile_validation_node)
    workflow.add_node("jd_requirement_analyzer", _jd_requirement_analyzer_node)
    workflow.add_node("company_context_researcher", _company_context_researcher_node)
    workflow.add_node("supermemory_retriever", _supermemory_retriever_node)
    workflow.add_node("project_relevance_ranker", _project_relevance_ranker_node)
    workflow.add_node("evidence_and_claim_validator", _evidence_and_claim_validator_node)
    workflow.add_node("resume_planner_and_section_selector", _resume_planner_and_section_selector_node)
    workflow.add_node("llm_router_and_prompt_manager", _llm_router_and_prompt_manager_node)
    workflow.add_node("resume_content_writer", _resume_content_writer_node)
    workflow.add_node("independent_factual_verifier", _independent_factual_verifier_node)
    workflow.add_node("template_renderer_and_latex_builder", _template_renderer_and_latex_builder_node)
    workflow.add_node("pdf_compiler_and_text_extractor", _pdf_compiler_and_text_extractor_node)
    workflow.add_node("one_page_and_layout_validator", _one_page_and_layout_validator_node)
    workflow.add_node("ats_compatibility_verifier", _ats_compatibility_verifier_node)
    workflow.add_node("revision_controller", _revision_controller_node)
    workflow.add_node("llmops_telemetry_and_evaluation", _llmops_telemetry_and_evaluation_node)
    workflow.add_node("versioning_and_export_service", _versioning_and_export_service_node)
    workflow.add_node("resume_preview_and_approval", _resume_preview_and_approval_node)

    # 1. Deterministic Profile Validation entry
    workflow.add_edge(START, "input_and_profile_validation")
    workflow.add_conditional_edges(
        "input_and_profile_validation",
        _route_after_profile_validation,
        {
            "needs_profile_sync": END,
            "jd_requirement_analyzer": "jd_requirement_analyzer",
        },
    )

    # 2 & 3. JD Requirements -> Parallel Context Researcher || SuperMemory Retriever -> Ranker
    workflow.add_edge("jd_requirement_analyzer", "company_context_researcher")
    workflow.add_edge("jd_requirement_analyzer", "supermemory_retriever")
    workflow.add_edge("company_context_researcher", "project_relevance_ranker")
    workflow.add_edge("supermemory_retriever", "project_relevance_ranker")

    # 4. Ranking -> Claim Pack -> Planner -> LLM Router -> Writer
    workflow.add_edge("project_relevance_ranker", "evidence_and_claim_validator")
    workflow.add_edge("evidence_and_claim_validator", "resume_planner_and_section_selector")
    workflow.add_edge("resume_planner_and_section_selector", "llm_router_and_prompt_manager")
    workflow.add_edge("llm_router_and_prompt_manager", "resume_content_writer")

    # 5. Verification, Rendering, Compilation, Layout & ATS -> Revision Controller
    workflow.add_edge("resume_content_writer", "independent_factual_verifier")
    workflow.add_edge("independent_factual_verifier", "template_renderer_and_latex_builder")
    workflow.add_edge("template_renderer_and_latex_builder", "pdf_compiler_and_text_extractor")
    workflow.add_edge("pdf_compiler_and_text_extractor", "one_page_and_layout_validator")
    workflow.add_edge("one_page_and_layout_validator", "ats_compatibility_verifier")
    workflow.add_edge("ats_compatibility_verifier", "revision_controller")

    workflow.add_conditional_edges(
        "revision_controller",
        _route_after_revision_controller,
        {
            "project_relevance_ranker": "project_relevance_ranker",
            "resume_content_writer": "resume_content_writer",
            "llmops_telemetry_and_evaluation": "llmops_telemetry_and_evaluation",
        },
    )

    # 6. Telemetry -> Export -> HITL Preview & Approval Loop (back to Ranker or Writer only)
    workflow.add_edge("llmops_telemetry_and_evaluation", "versioning_and_export_service")
    workflow.add_edge("versioning_and_export_service", "resume_preview_and_approval")
    workflow.add_conditional_edges(
        "resume_preview_and_approval",
        _route_after_preview_approval,
        {
            "project_relevance_ranker": "project_relevance_ranker",
            "resume_content_writer": "resume_content_writer",
            "done": END,
        },
    )

    return workflow.compile(checkpointer=checkpointer or _orchestrator_checkpointer)


_resume_orchestrator_graph = build_resume_orchestrator_graph()


@traceable(
    name="run_resume_orchestrator",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def run_resume_orchestrator(
    *,
    user_id: str,
    role: str,
    jd: str,
    template: str = "auto",
    url: Optional[str] = None,
    company: str = "",
    enable_hitl: bool = False,
    hitl_approved: bool = False,
    require_profile_sync_check: bool = True,
    max_projects: int = 2,
    max_revisions: int = 3,
    thread_id: Optional[str] = None,
    profile: Optional[dict[str, Any]] = None,
    verified_company_info: Optional[str] = None,
    selected_github_repos: Optional[list[dict[str, Any]]] = None,
    selected_profile_projects: Optional[list[dict[str, Any]]] = None,
    selected_experience: Optional[list[dict[str, Any]]] = None,
    selected_skills: Optional[list[str]] = None,
    supermemory_client_cls: Any = None,
) -> dict[str, Any]:
    """Execute the Resume Generation & LLMOps Orchestrator graph."""
    tid = thread_id or str(uuid.uuid4())
    initial_state: ResumeOrchestratorState = {
        "user_id": user_id,
        "role": role,
        "company": company or (url or "Target Company"),
        "url": url,
        "jd": jd,
        "template": template,
        "thread_id": tid,
        "enable_hitl": enable_hitl,
        "hitl_approved": hitl_approved,
        "require_profile_sync_check": require_profile_sync_check,
        "max_projects": max_projects,
        "max_revisions": max_revisions,
        "verified_company_info": verified_company_info,
        "selected_github_repos": selected_github_repos,
        "selected_profile_projects": selected_profile_projects,
        "selected_experience": selected_experience,
        "selected_skills": selected_skills,
        "supermemory_client_cls": supermemory_client_cls,
        "stage_timings_ms": {},
        "token_usage": {},
    }
    if profile is not None:
        initial_state["profile"] = dict(profile)

    configure_langsmith_env()
    config = build_langgraph_trace_config(
        run_name="Resume Generation & LLMOps Orchestrator",
        user_id=user_id,
        thread_id=tid,
        tags=["orchestrator:resume"],
    )
    output = await _resume_orchestrator_graph.ainvoke(initial_state, config=config)
    interrupt_payload = None
    if isinstance(output, dict) and "__interrupt__" in output and output["__interrupt__"]:
        first_int = output["__interrupt__"][0]
        interrupt_payload = getattr(first_int, "value", first_int)
        return {
            "status": "AWAITING_APPROVAL",
            "thread_id": tid,
            "interrupt": interrupt_payload,
            "state": _sanitize_orchestrator_io(output),
        }
    return {
        "status": output.get("status", "READY"),
        "needs_profile_sync": bool(output.get("needs_profile_sync", False)),
        "thread_id": tid,
        "state": _sanitize_orchestrator_io(output),
    }


@traceable(
    name="resume_orchestrator_hitl",
    run_type="chain",
    process_inputs=_sanitize_orchestrator_io,
    process_outputs=_sanitize_orchestrator_io,
)
async def resume_orchestrator_hitl(
    *,
    thread_id: str,
    decision: dict[str, Any],
) -> dict[str, Any]:
    """Resume a paused HITL Resume Orchestrator thread without restarting Profile Validation."""
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "run_name": "Resume Orchestrator HITL Loop",
    }
    output = await _resume_orchestrator_graph.ainvoke(Command(resume=decision), config=config)
    if isinstance(output, dict) and "__interrupt__" in output and output["__interrupt__"]:
        first_int = output["__interrupt__"][0]
        return {
            "status": "AWAITING_APPROVAL",
            "thread_id": thread_id,
            "interrupt": getattr(first_int, "value", first_int),
            "state": _sanitize_orchestrator_io(output),
        }
    return {
        "status": output.get("status", "APPROVED"),
        "thread_id": thread_id,
        "state": _sanitize_orchestrator_io(output),
    }


async def get_orchestrator_thread_state(thread_id: str) -> Optional[dict[str, Any]]:
    snapshot = await _resume_orchestrator_graph.aget_state({"configurable": {"thread_id": thread_id}})
    values = getattr(snapshot, "values", None)
    return dict(values) if isinstance(values, dict) and values else None
