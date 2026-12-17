"""
backend/app/agents/pipeline.py
Async multi-agent resume generation pipeline.
Flow: Template select → Agent1 Generate → Agent2 Verify (loop) → LLM3 Polish → PDF
"""

from __future__ import annotations

import base64
import re
from datetime import datetime
from textwrap import dedent
from typing import Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.llm import invoke_chat
from app.agents.verifier_agent import verify_resume_with_groq_agent
from app.core.config import get_settings
from app.core.database import get_db
from app.core.langsmith import build_langgraph_trace_config, configure_langsmith_env
from app.services.pdf_service import compile_latex_to_pdf, validate_latex
from app.services.latex_templates import get_template, get_template_names, is_overleaf_template, is_valid_template
from app.services.template_loader import (
    is_custom_template_key,
    read_loaded_template_tex,
    use_user_template,
)
from app.services.ats_mcp_service import evaluate_resume_with_ats_mcp
from app.services.secrets_service import (
    GeminiKeyBlockedError,
    has_effective_gemini,
    use_agent_name,
    use_user_gemini_context,
)

settings = get_settings()

MAX_ITER = 5

# ── Step event type for SSE streaming ────────────────────────────────────────

class PipelineStep:
    def __init__(self, msg: str, pct: int, data: dict | None = None):
        self.message = msg
        self.percent = pct
        self.data = data or {}


class PipelineResult:
    def __init__(self):
        self.template_key: str = ""
        self.iterations: int = 0
        self.verification_result: dict = {}
        self.final_latex: str = ""
        self.pdf_bytes: Optional[bytes] = None
        self.pdf_success: bool = False
        self.pdf_error: str = ""
        self.success: bool = False
        self.error: str = ""
        self.fallback_used: bool = False


# ── Agent 1: Generator ────────────────────────────────────────────────────────

_GEN_SYSTEM = dedent("""\
You are an expert LaTeX resume writer specialising in ATS-optimised, one-page resumes.

Rules:
1. Analyse the job description and candidate profile.
2. Fill ALL {{PLACEHOLDER}} tokens in the template.
3. Ensure resume fits on ONE page — use tight spacing.
4. Use strong action verbs and quantifiable achievements.
5. Match keywords from the job description.
6. Output ONLY valid, compilable LaTeX — no markdown fences, no explanation.
7. Do NOT hallucinate experience or skills not present in the profile.
8. Escape LaTeX special chars: %, &, $, #, _, ^, {, }.
""")


async def _run_agent1(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    template_key: str,
    template_latex: str,
    feedback: str = "",
) -> str:
    """Generate LaTeX resume through LangChain, or use the deterministic fallback."""
    import json

    if not has_effective_gemini(settings):
        return _deterministic_fill(template_latex, profile, job_role, company)

    try:
        profile_json = json.dumps(profile, indent=2, default=str)
        feedback_block = f"\n\n## Previous Attempt Feedback\n{feedback}" if feedback else ""
        overleaf_hint = (
            "\nNote: This is an Overleaf CV reference template without {{PLACEHOLDER}} tokens. "
            "Preserve its visual layout, typography, colors, and sections, replace all sample text "
            "with verified candidate data, and ensure self-contained pdflatex compilability."
            if (is_overleaf_template(template_key) or "{{NAME}}" not in template_latex)
            else ""
        )
        user_msg = dedent(f"""\
## Target Role
Job Role: {job_role}
Company: {company}

## Job Description
{job_description}

## Candidate Profile (JSON)
{profile_json}

## Template: {template_key}{overleaf_hint}
Fill ALL {{PLACEHOLDER}} tokens (or adapt the Overleaf layout completely):
{template_latex[:9000]}
{feedback_block}

## Output
Return ONLY the complete, compilable LaTeX source code.
""")
        with use_agent_name("pipeline_generate"):
            raw = await invoke_chat(
                _GEN_SYSTEM,
                user_msg,
                temperature=0.3,
                max_tokens=4096,
            )
        return _strip_fences(raw)
    except GeminiKeyBlockedError:
        raise
    except Exception:
        return _deterministic_fill(template_latex, profile, job_role, company)


# ── Agent 2: Verifier (Compile PDF + ATS Engine MCP) ──────────────────────────

async def _run_agent2(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    latex_source: str,
    user_id: Optional[str] = None,
) -> tuple[dict, bool, Optional[bytes], str]:
    """
    Agent 2 (Verifier Agent): Compile generated LaTeX to PDF, then use Groq model
    acting as an agent to invoke `@veriworkly/ats-engine-mcp` + other checks.
    """
    _ = (job_role, company)
    return await verify_resume_with_groq_agent(
        latex_source=latex_source,
        job_description=job_description,
        profile=profile,
        user_id=user_id,
        compile_fn=compile_latex_to_pdf,
        ats_eval_fn=evaluate_resume_with_ats_mcp,
    )


# ── Main async pipeline ───────────────────────────────────────────────────────

class PipelineState(TypedDict, total=False):
    job_role: str
    company: str
    job_description: str
    profile: dict
    user_id: str
    requested_template_key: str
    template_key: str
    template_latex: str
    resume_id: Optional[str]
    latex_source: str
    feedback: str
    verification: dict
    iterations: int
    pdf_success: bool
    pdf_bytes: Optional[bytes]
    pdf_error: str


async def _select_template(state: PipelineState) -> dict:
    template_key = (state["requested_template_key"] or "").strip().lower()
    # Step 1: Template selection
    is_custom = is_custom_template_key(template_key)
    if template_key == "auto" or (not is_custom and not is_valid_template(template_key)):
        template_key = "classic"
        is_custom = False
    return {
        "template_key": template_key,
        "template_latex": "" if (is_custom or is_overleaf_template(template_key)) else get_template(template_key),
        "feedback": "",
        "iterations": 0,
    }


async def _generate_resume(state: PipelineState) -> dict:
    tpl_key = state["template_key"]
    if not (state.get("template_latex") or "").strip():
        async with use_user_template(tpl_key, state.get("user_id")) as temp_dir:
            tpl_tex = read_loaded_template_tex(temp_dir) or get_template(tpl_key)
            latex_source = await _run_agent1(
                job_role=state["job_role"],
                company=state["company"],
                job_description=state["job_description"],
                profile=state["profile"],
                template_key=tpl_key,
                template_latex=tpl_tex,
                feedback=state.get("feedback", ""),
            )
    else:
        latex_source = await _run_agent1(
            job_role=state["job_role"],
            company=state["company"],
            job_description=state["job_description"],
            profile=state["profile"],
            template_key=tpl_key,
            template_latex=state["template_latex"],
            feedback=state.get("feedback", ""),
        )
    return {"latex_source": latex_source}


async def _verify_resume(state: PipelineState) -> dict:
    verification, pdf_success, pdf_bytes, pdf_error = await _run_agent2(
        job_role=state["job_role"],
        company=state["company"],
        job_description=state["job_description"],
        profile=state["profile"],
        latex_source=state["latex_source"],
        user_id=state.get("user_id"),
    )
    return {
        "verification": verification,
        "iterations": state["iterations"] + 1,
        "feedback": verification.get("feedback", ""),
        "pdf_success": pdf_success,
        "pdf_bytes": pdf_bytes,
        "pdf_error": pdf_error,
    }


def _route_after_verification(state: PipelineState) -> str:
    if state["verification"].get("passed") or state["iterations"] >= MAX_ITER:
        return "finalize"
    return "generate"


async def _finalize_pipeline(state: PipelineState) -> dict:
    pdf_success = bool(state.get("pdf_success"))
    pdf_bytes = state.get("pdf_bytes")
    pdf_error = state.get("pdf_error", "")
    if not pdf_success or not pdf_bytes:
        pdf_success, pdf_bytes, pdf_error = await compile_latex_to_pdf(state["latex_source"])
    await _save_to_db(
        user_id=state["user_id"],
        resume_id=state.get("resume_id"),
        job_role=state["job_role"],
        company=state["company"],
        job_description=state["job_description"],
        template_key=state["template_key"],
        latex_output=state["latex_source"],
        pdf_bytes=pdf_bytes,
        iterations=state["iterations"],
        verification=state["verification"],
    )
    return {
        "pdf_success": pdf_success,
        "pdf_bytes": pdf_bytes,
        "pdf_error": pdf_error,
    }


def _build_pipeline_graph():
    workflow = StateGraph(PipelineState)
    workflow.add_node("select_template", _select_template)
    workflow.add_node("generate", _generate_resume)
    workflow.add_node("verify", _verify_resume)
    workflow.add_node("finalize", _finalize_pipeline)
    workflow.add_edge(START, "select_template")
    workflow.add_edge("select_template", "generate")
    workflow.add_edge("generate", "verify")
    workflow.add_conditional_edges(
        "verify",
        _route_after_verification,
        {"generate": "generate", "finalize": "finalize"},
    )
    workflow.add_edge("finalize", END)
    return workflow.compile()


_pipeline_graph = _build_pipeline_graph()


async def run_pipeline(
    job_role: str,
    company: str,
    job_description: str,
    profile: dict,
    user_id: str,
    template_key: str = "auto",
    resume_id: Optional[str] = None,
) -> PipelineResult:
    configure_langsmith_env(settings)
    trace_config = build_langgraph_trace_config(
        run_name="resume_pipeline",
        user_id=user_id,
        tags=["pipeline", template_key],
        metadata={"job_role": job_role, "company": company, "template_key": template_key},
    )
    async with use_user_gemini_context(user_id):
        used_gemini = has_effective_gemini(settings)
        state = await _pipeline_graph.ainvoke(
            {
                "job_role": job_role,
                "company": company,
                "job_description": job_description,
                "profile": profile,
                "user_id": user_id,
                "requested_template_key": template_key,
                "resume_id": resume_id,
            },
            config=trace_config,
        )
    result = PipelineResult()
    result.template_key = state["template_key"]
    result.iterations = state["iterations"]
    result.verification_result = state["verification"]
    result.final_latex = state["latex_source"]
    result.pdf_success = state["pdf_success"]
    result.pdf_bytes = state["pdf_bytes"]
    result.pdf_error = state["pdf_error"]
    result.success = True
    result.fallback_used = not used_gemini
    return result


async def _save_to_db(
    user_id: str,
    resume_id: Optional[str],
    job_role: str,
    company: str,
    job_description: str,
    template_key: str,
    latex_output: str,
    pdf_bytes: Optional[bytes],
    iterations: int,
    verification: dict,
) -> None:
    try:
        db = get_db()
        doc = {
            "user_id": user_id,
            "title": f"{job_role} @ {company}",
            "job_role": job_role,
            "company": company,
            "job_description": job_description[:2000],
            "template_key": template_key,
            "latex_output": latex_output,
            "pdf_base64": base64.b64encode(pdf_bytes).decode() if pdf_bytes else None,
            "agent1_iterations": iterations,
            "verified": verification.get("passed", False),
            "verification_score": verification.get("score", 0),
            "verification_notes": verification.get("feedback", ""),
            "jd_match_score": verification.get("similarity_score", verification.get("jd_match_score", 0)),
            "experience_relevance_score": verification.get("experience_relevance_score", 0),
            "ats_score": verification.get("ats_score", verification.get("score", 0)),
            "updated_at": datetime.utcnow(),
        }
        if resume_id:
            from bson import ObjectId
            await db.resumes.update_one(
                {"_id": ObjectId(resume_id)},
                {"$set": doc},
            )
        else:
            doc["created_at"] = datetime.utcnow()
            await db.resumes.insert_one(doc)
    except Exception:
        pass  # non-fatal


# ── Utilities ─────────────────────────────────────────────────────────────────

def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:latex)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _deterministic_fill(
    template_latex: str,
    profile: dict,
    job_role: str,
    company: str,
) -> str:
    """Fill template placeholders with profile data (no LLM)."""
    if "{{NAME}}" not in template_latex:
        template_latex = get_template("executive")
    exp = profile.get("experience", [{}])
    edu = profile.get("education", [{}])
    projs = profile.get("projects", [{}])

    replacements = {
        "{{NAME}}": profile.get("full_name", "Your Name"),
        "{{PHONE}}": profile.get("phone", ""),
        "{{EMAIL}}": profile.get("email", ""),
        "{{LINKEDIN}}": profile.get("linkedin", ""),
        "{{GITHUB}}": profile.get("github", ""),
        "{{EXTRA_LINKS}}": "",
        "{{SKILLS}}": ", ".join(profile.get("skills", [])),
        "{{LANGUAGES}}": ", ".join(profile.get("languages", [])),
        "{{EDUCATION_ENTRIES}}": _format_edu(edu),
        "{{EXPERIENCE_ENTRIES}}": _format_exp(exp),
        "{{PROJECT_ENTRIES}}": _format_proj(projs),
        "{{ACHIEVEMENTS_SECTION}}": "",
        "{{COMPETITIVE_SECTION}}": "",
    }
    result = template_latex
    for k, v in replacements.items():
        result = result.replace(k, _escape_latex(v) if k in [
            "{{NAME}}", "{{PHONE}}", "{{EMAIL}}"
        ] else v)
    return result


def _escape_latex(s: str) -> str:
    for ch, esc in [("&", "\\&"), ("%", "\\%"), ("$", "\\$"), ("#", "\\#"),
                    ("_", "\\_"), ("^", "\\^"), ("{", "\\{"), ("}", "\\}")]:
        s = s.replace(ch, esc)
    return s


def _format_exp(entries: list[dict]) -> str:
    lines = []
    for e in entries:
        lines.append(
            f"\\resumeSubheading{{{_escape_latex(e.get('company',''))}}}"
            f"{{{e.get('duration','')}}}"
            f"{{{_escape_latex(e.get('role',''))}}}"
            f"{{{e.get('location','')}}}"
        )
        bullets = e.get("bullets", [])
        if bullets:
            lines.append("\\resumeItemListStart")
            for b in bullets:
                lines.append(f"  \\resumeItem{{{_escape_latex(b)}}}")
            lines.append("\\resumeItemListEnd")
    return "\n".join(lines)


def _format_edu(entries: list[dict]) -> str:
    lines = []
    for e in entries:
        gpa = f" — GPA: {e.get('gpa')}" if e.get("gpa") else ""
        lines.append(
            f"\\resumeSubheading{{{_escape_latex(e.get('institution',''))}}}"
            f"{{{e.get('duration','')}}}"
            f"{{{_escape_latex(e.get('degree','') + ' in ' + e.get('field',''))}}}"
            f"{{{_escape_latex(gpa)}}}"
        )
    return "\n".join(lines)


def _format_proj(entries: list[dict]) -> str:
    lines = []
    for p in entries:
        lines.append(
            f"\\resumeProjectHeading{{\\textbf{{{_escape_latex(p.get('name',''))}}}"
            f" $|$ \\emph{{{_escape_latex(p.get('tech_stack',''))}}}}}"
            f"{{{p.get('duration','')}}}"
        )
        bullets = p.get("bullets", [])
        if bullets:
            lines.append("\\resumeItemListStart")
            for b in bullets:
                lines.append(f"  \\resumeItem{{{_escape_latex(b)}}}")
            lines.append("\\resumeItemListEnd")
    return "\n".join(lines)
