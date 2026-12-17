"""
backend/app/agents/verifier_agent.py

Verifier Agent ("ATS check with MCP and other checks").
Uses the same Groq model (`groq_agent_model` / user Secrets selection) acting as a
tool-calling agent that invokes `@veriworkly/ats-engine-mcp` (`check_resume`) and
combines the MCP score with structural, LaTeX, PDF compilation, anti-hallucination,
and one-page formatting checks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from textwrap import dedent
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from app.agents.fallback import fallback_parse_jd
from app.agents.llm import build_groq_chat_model, get_active_groq_model
from app.core.config import get_settings
from app.core.langsmith import configure_langsmith_env, traceable
from app.services.ats_mcp_service import (
    ATS_SCORE_THRESHOLD,
    SIMILARITY_SCORE_THRESHOLD,
    evaluate_resume_with_ats_mcp,
    extract_plain_text_from_latex,
)
from app.services.latex_templates import get_template_names, is_valid_template
from app.services.template_loader import is_custom_template_key
from app.services.pdf_service import compile_latex_to_pdf, get_pdf_page_count, validate_latex
from app.services.secrets_service import (
    classify_gemini_error,
    extract_token_usage,
    get_active_groq_context,
    has_effective_groq,
    record_gemini_usage,
    use_agent_name,
    use_user_groq_context,
)

_VERIFIER_SYSTEM = dedent("""\
You are the Resume Verifier Agent (Groq). You MUST invoke the `ats_engine_mcp_check` tool
to obtain official ATS readiness and JD similarity scores, and you should also inspect
`other_resume_quality_checks` and `resume_eval_checks` (JD match coverage, LaTeX/PDF
validity, and whether the final resume can open cleanly in the Editor).

After inspecting the tool output(s), return ONLY a compact JSON object:
{
  "content_passed": true | false,
  "content_issues": ["<concise issue if any>"],
  "feedback": "<1-2 concise actionable sentences for Gemini/Human-in-the-Loop>"
}

Rules:
- Always call `ats_engine_mcp_check` first before writing your final JSON.
- Check JD alignment, missing required skills, unfilled {{PLACEHOLDER}} tokens,
  missing sections, one-page bloat, and editor openability.
- Do NOT invent ATS scores; rely on the MCP tool output and eval checks.
""")

_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


def compute_resume_evals(
    *,
    latex_source: str,
    job_description: str = "",
    job_role: str = "",
    company: str = "",
    template_key: str = "executive",
    profile: Optional[dict[str, Any]] = None,
    pdf_success: bool = False,
    pdf_error: str = "",
    ats_score: Optional[int] = None,
    similarity_score: Optional[int] = None,
    matched_keywords: Optional[list[str]] = None,
    missing_keywords: Optional[list[str]] = None,
    other_checks: Optional[dict[str, Any]] = None,
    page_count: Optional[int] = None,
) -> dict[str, Any]:
    """
    Compute structured evaluation checks ('evals') for both HITL review and final verification:
    - JD match & keyword coverage eval
    - ATS readiness eval (when MCP/fallback ATS score is available)
    - LaTeX & PDF structural eval
    - Editor compatibility eval (whether the final resume can open cleanly in /editor/:id)
    """
    checks = other_checks or run_other_resume_checks(
        latex_source=latex_source,
        profile=profile,
        pdf_success=pdf_success,
        pdf_error=pdf_error,
        page_count=page_count,
    )
    plain_text = extract_plain_text_from_latex(latex_source)
    plain_low = plain_text.lower()

    # 1) JD keyword coverage & role alignment
    jd_keywords: list[str] = []
    if job_description and job_description.strip():
        parsed_jd = fallback_parse_jd(job_description)
        jd_keywords = list(dict.fromkeys([*parsed_jd.hard_skills, *parsed_jd.soft_skills]))
    if not jd_keywords and job_description:
        jd_keywords = list(
            dict.fromkeys(
                w
                for w in re.findall(r"\b[A-Za-z][A-Za-z0-9.+#/-]{2,20}\b", job_description)
                if w.lower() not in {"with", "that", "this", "from", "will", "have", "your", "team", "work", "role", "about", "years", "experience", "build"}
            )
        )[:15]

    computed_matched = [kw for kw in jd_keywords if kw.lower() in plain_low]
    computed_missing = [kw for kw in jd_keywords if kw.lower() not in plain_low]
    effective_matched = matched_keywords if matched_keywords else computed_matched
    effective_missing = missing_keywords if missing_keywords else computed_missing
    total_kw = len(effective_matched) + len(effective_missing)
    keyword_coverage_pct = (
        int(round((len(effective_matched) / total_kw) * 100)) if total_kw > 0 else 100
    )

    role_tokens = [
        tok for tok in re.findall(r"[a-z0-9]{3,}", (job_role or "").lower())
        if tok not in {"and", "the", "for", "with"}
    ]
    role_aligned = (
        any(tok in plain_low for tok in role_tokens) if role_tokens else True
    )
    effective_jd_match = (
        int(similarity_score)
        if similarity_score is not None
        else keyword_coverage_pct
    )

    # 2) Editor openability check (matches /editor/:id and GET /api/v1/resumes/{id})
    valid_latex = bool(checks.get("latex_valid"))
    placeholders_clean = bool(checks.get("placeholders_clean"))
    has_latex_output = bool((latex_source or "").strip()) and len(plain_text) >= 20
    has_template_key = is_custom_template_key(template_key) or is_valid_template(template_key)
    has_job_metadata = bool((job_role or "").strip() or (company or "").strip() or len(plain_text) >= 20)
    editor_issues: list[str] = []
    if not has_latex_output:
        editor_issues.append("Missing or empty LaTeX resume output.")
    if not valid_latex:
        editor_issues.append("LaTeX syntax is invalid for editor preview/export.")
    if not placeholders_clean:
        editor_issues.append("Unfilled template placeholders remain in LaTeX output.")
    if not has_template_key:
        editor_issues.append(f"Unsupported template_key '{template_key}'.")

    can_open_in_editor = len(editor_issues) == 0

    ats_passed = (
        (int(ats_score) > ATS_SCORE_THRESHOLD)
        if ats_score is not None
        else None
    )
    jd_match_passed = effective_jd_match > SIMILARITY_SCORE_THRESHOLD
    effective_page_count = page_count if page_count is not None else checks.get("page_count")
    if effective_page_count is not None:
        one_page_ok = int(effective_page_count) <= 1
    else:
        one_page_ok = 20 <= int(checks.get("plain_char_count", 0)) <= 8500
    overall_passed = (
        bool(checks.get("passed"))
        and can_open_in_editor
        and jd_match_passed
        and one_page_ok
        and (ats_passed if ats_passed is not None else True)
    )

    return {
        "ats_eval": {
            "ats_score": ats_score,
            "threshold": ATS_SCORE_THRESHOLD,
            "passed": ats_passed,
        },
        "jd_match_eval": {
            "jd_match_score": effective_jd_match,
            "threshold": SIMILARITY_SCORE_THRESHOLD,
            "keyword_coverage_pct": keyword_coverage_pct,
            "matched_keywords": effective_matched[:15],
            "missing_keywords": effective_missing[:15],
            "role_aligned": role_aligned,
            "passed": jd_match_passed,
        },
        "latex_and_pdf_eval": {
            "latex_valid": valid_latex,
            "placeholders_clean": placeholders_clean,
            "pdf_compiled": bool(checks.get("pdf_compiled")),
            "page_count": effective_page_count,
            "one_page_ok": one_page_ok,
            "plain_char_count": int(checks.get("plain_char_count", 0)),
            "issues": list(checks.get("issues") or []),
            "warnings": list(checks.get("warnings") or []),
        },
        "editor_eval": {
            "can_open_in_editor": can_open_in_editor,
            "checks": {
                "has_latex_output": has_latex_output,
                "latex_valid": valid_latex,
                "placeholders_clean": placeholders_clean,
                "has_template_key": has_template_key,
                "has_job_metadata": has_job_metadata,
            },
            "issues": editor_issues,
        },
        "overall_passed": overall_passed,
    }


def run_other_resume_checks(
    *,
    latex_source: str,
    profile: Optional[dict[str, Any]] = None,
    pdf_success: bool = True,
    pdf_error: str = "",
    page_count: Optional[int] = None,
) -> dict[str, Any]:
    """
    Deterministic 'other checks' complementary to ATS Engine MCP:
    - LaTeX structural validity
    - No unfilled {{PLACEHOLDER}} tokens
    - Candidate name / identity present when provided
    - Core sections present (Experience/Projects, Education, Skills)
    - Strict 1-page PDF page count & length sanity
    """
    issues: list[str] = []
    warnings: list[str] = []
    valid_latex, latex_issues = validate_latex(latex_source)
    if not valid_latex:
        issues.extend(latex_issues)

    placeholders = sorted(set(_PLACEHOLDER_RE.findall(latex_source or "")))
    if placeholders:
        issues.append(f"Unfilled template placeholders: {', '.join(placeholders[:5])}")

    plain_text = extract_plain_text_from_latex(latex_source)
    if len(plain_text) < 20:
        issues.append("Generated resume text is empty or too short.")
    elif len(plain_text) > 8500:
        issues.append("Resume content exceeds one-page length budget (>8500 chars).")

    if page_count is not None and page_count > 1:
        issues.append(
            f"Resume compiled to {page_count} pages; tighten bullets and spacing to fit strictly on 1 page"
        )

    full_name = str((profile or {}).get("full_name") or "").strip()
    if full_name and full_name.lower() not in (latex_source or "").lower():
        warnings.append(f"Candidate name '{full_name}' missing from generated LaTeX.")

    latex_low = (latex_source or "").lower()
    has_sections = any(
        marker in latex_low
        for marker in ("\\section{experience}", "\\section{professional experience}", "\\section{projects}", "\\section{research", "\\section{education}", "\\section{skills")
    )
    if not has_sections:
        warnings.append("Missing standard resume sections (Experience/Projects/Education/Skills).")

    if pdf_error and not pdf_success:
        warnings.append(f"PDF compilation warning: {pdf_error[:140]}")

    return {
        "passed": len(issues) == 0,
        "latex_valid": valid_latex,
        "placeholders_clean": len(placeholders) == 0,
        "pdf_compiled": bool(pdf_success),
        "page_count": page_count,
        "plain_char_count": len(plain_text),
        "issues": issues,
        "warnings": warnings,
    }


def _strip_think_and_parse_json(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group())
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _sanitize_verifier_outputs(outputs: Any) -> Any:
    """Strip raw binary/base64 PDF bytes from LangSmith traces, logging size & page_count metadata."""
    if isinstance(outputs, tuple) and len(outputs) == 4:
        review, pdf_ok, pdf_bytes, pdf_err = outputs
        return {
            "review": review,
            "pdf_success": bool(pdf_ok),
            "pdf_size_bytes": len(pdf_bytes) if isinstance(pdf_bytes, (bytes, bytearray)) else 0,
            "page_count": (review or {}).get("page_count") if isinstance(review, dict) else None,
            "pdf_error": pdf_err,
        }
    return outputs


@traceable(
    name="verifier_agent",
    run_type="chain",
    process_inputs=lambda inputs: {
        k: v for k, v in inputs.items() if k not in ("compile_fn", "ats_eval_fn")
    },
    process_outputs=_sanitize_verifier_outputs,
)
async def verify_resume_with_groq_agent(
    *,
    latex_source: str,
    job_description: str = "",
    summary: str = "",
    profile: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
    job_role: str = "",
    company: str = "",
    template_key: str = "executive",
    compile_fn: Callable[[str], Awaitable[tuple[bool, Optional[bytes], str]]] = compile_latex_to_pdf,
    ats_eval_fn: Callable[..., Awaitable[dict[str, Any]]] = evaluate_resume_with_ats_mcp,
) -> tuple[dict[str, Any], bool, Optional[bytes], str]:
    """
    Execute the Verifier Agent ("ATS check with MCP and other checks"):
    1. Validate LaTeX & compile PDF.
    2. Run deterministic 'other checks' + structured resume evals (JD match, editor check).
    3. Use the same Groq model acting as a tool-calling agent to invoke `@veriworkly/ats-engine-mcp`
       and synthesize verification feedback (gracefully falling back to direct MCP when Groq
       is unconfigured or unavailable).
    """
    settings = get_settings()
    configure_langsmith_env(settings)

    valid, latex_issues = validate_latex(latex_source)
    if not valid:
        other_checks = run_other_resume_checks(
            latex_source=latex_source,
            profile=profile,
            pdf_success=False,
            pdf_error=f"LaTeX validation failed: {'; '.join(latex_issues)}",
        )
        structural_evals = compute_resume_evals(
            latex_source=latex_source,
            job_description=(job_description or summary or "").strip(),
            job_role=job_role,
            company=company,
            template_key=template_key,
            profile=profile,
            pdf_success=False,
            pdf_error=f"LaTeX validation failed: {'; '.join(latex_issues)}",
            ats_score=40,
            similarity_score=0,
            other_checks=other_checks,
        )
        return (
            {
                "score": 40,
                "ats_score": 40,
                "similarity_score": 0,
                "jd_match_score": 0,
                "experience_relevance_score": 0,
                "latex_valid": False,
                "passed": False,
                "feedback": f"Invalid LaTeX syntax: {'; '.join(latex_issues)}",
                "issues": latex_issues,
                "other_checks": other_checks,
                "evals": structural_evals,
                "can_open_in_editor": structural_evals["editor_eval"]["can_open_in_editor"],
                "groq_agent_used": False,
                "mcp_invoked": False,
                "mode": "structural",
            },
            False,
            None,
            f"LaTeX validation failed: {'; '.join(latex_issues)}",
        )

    t_compile = time.monotonic()
    pdf_success, pdf_bytes, pdf_error = await compile_fn(latex_source)
    logger.info(
        "[GEN-TRACE] verifier compile_fn done ok=%s pdf_bytes=%d dt=%.2fs err=%s",
        pdf_success,
        len(pdf_bytes or b""),
        time.monotonic() - t_compile,
        (pdf_error or "")[:160],
    )
    page_count = get_pdf_page_count(pdf_bytes) if pdf_success and pdf_bytes else None
    other_checks = run_other_resume_checks(
        latex_source=latex_source,
        profile=profile,
        pdf_success=pdf_success,
        pdf_error=pdf_error if not pdf_success else "",
        page_count=page_count,
    )

    effective_jd = (job_description or summary or "").strip()
    pre_evals = compute_resume_evals(
        latex_source=latex_source,
        job_description=effective_jd,
        job_role=job_role,
        company=company,
        template_key=template_key,
        profile=profile,
        pdf_success=pdf_success,
        pdf_error=pdf_error if not pdf_success else "",
        other_checks=other_checks,
        page_count=page_count,
    )
    mcp_result_holder: dict[str, Any] = {}
    mcp_invoked_by_groq = False

    @tool
    async def ats_engine_mcp_check(focus_note: str = "") -> str:
        """Invoke `@veriworkly/ats-engine-mcp` (`check_resume`) on the generated resume against the JD."""
        nonlocal mcp_invoked_by_groq
        _ = focus_note
        if "result" not in mcp_result_holder:
            mcp_result_holder["result"] = await ats_eval_fn(
                pdf_bytes=pdf_bytes if pdf_success else None,
                latex_source=latex_source,
                job_description=effective_jd,
            )
        mcp_invoked_by_groq = True
        return json.dumps(mcp_result_holder["result"], default=str)

    @tool
    def other_resume_quality_checks() -> str:
        """Return structural, placeholder, candidate identity, section, and one-page checks."""
        return json.dumps(other_checks, default=str)

    @tool
    def resume_eval_checks() -> str:
        """Return JD keyword match evals and editor-openability compatibility checks."""
        return json.dumps(pre_evals, default=str)

    groq_agent_used = False
    groq_critique: dict[str, Any] = {}
    groq_model_used = ""

    async with use_user_groq_context(user_id):
        ctx = get_active_groq_context()
        groq_available = has_effective_groq(settings) and not (
            ctx is not None and ctx.source == "user_secret" and ctx.is_blocked
        )
        if groq_available:
            started = time.monotonic()
            groq_model_used = (ctx.model if ctx and ctx.model else None) or get_active_groq_model()
            try:
                with use_agent_name("verifier_agent"):
                    groq_llm = build_groq_chat_model(
                        temperature=0.0,
                        max_tokens=1024,
                        model=ctx.model if ctx else None,
                    )
                    agent_llm = groq_llm.bind_tools(
                        [ats_engine_mcp_check, other_resume_quality_checks, resume_eval_checks]
                    )
                    plain_preview = extract_plain_text_from_latex(latex_source)[:2200]
                    user_msg = dedent(f"""\
                    Job Description / Summary (excerpt):
                    {effective_jd[:1200]}

                    Pre-computed Structural & Other Checks:
                    {json.dumps(other_checks)}

                    Pre-computed JD Match & Editor Evals:
                    {json.dumps(pre_evals)}

                    Resume Text Excerpt:
                    {plain_preview}

                    Call ONLY `ats_engine_mcp_check` once to run the ATS Engine MCP check (the other checks and evals are already supplied above), then immediately return the final JSON verdict.
                    """)
                    messages: list[Any] = [
                        SystemMessage(content=_VERIFIER_SYSTEM),
                        HumanMessage(content=user_msg),
                    ]
                    tools_by_name = {
                        "ats_engine_mcp_check": ats_engine_mcp_check,
                        "other_resume_quality_checks": other_resume_quality_checks,
                        "resume_eval_checks": resume_eval_checks,
                    }
                    run_config = {
                        "run_name": "groq:verifier_agent",
                        "tags": ["groq", "verifier_agent", "mcp"],
                        "metadata": {
                            "agent": "verifier_agent",
                            "model": groq_model_used,
                            "user_id": user_id or "",
                        },
                    }
                    final_text = ""
                    for _turn in range(3):
                        ai_msg = await asyncio.wait_for(
                            agent_llm.ainvoke(messages, config=run_config),
                            timeout=35.0,
                        )
                        messages.append(ai_msg)
                        tool_calls = getattr(ai_msg, "tool_calls", None) or []
                        if not tool_calls:
                            content = getattr(ai_msg, "content", "")
                            final_text = (
                                content
                                if isinstance(content, str)
                                else "".join(
                                    part.get("text", "")
                                    for part in content
                                    if isinstance(part, dict)
                                )
                            )
                            break
                        for tc in tool_calls:
                            tc_name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")
                            tc_args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", {})
                            tc_id = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", "call-1")
                            tool_obj = tools_by_name.get(tc_name)
                            if tool_obj is None:
                                tool_output = json.dumps({"error": f"Unknown tool {tc_name}"})
                            else:
                                tool_output = await tool_obj.ainvoke(tc_args or {})
                            messages.append(
                                ToolMessage(content=str(tool_output), tool_call_id=str(tc_id))
                            )

                    groq_critique = _strip_think_and_parse_json(final_text)
                    groq_agent_used = True
                    latency_ms = int((time.monotonic() - started) * 1000)
                    p_tok, c_tok, t_tok, estimated = extract_token_usage(
                        messages[-1], user_msg, final_text
                    )
                    await record_gemini_usage(
                        status="success",
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        total_tokens=t_tok,
                        latency_ms=latency_ms,
                        agent="verifier_agent",
                        model_name=groq_model_used,
                        estimated=estimated,
                    )
            except Exception as exc:
                latency_ms = int((time.monotonic() - started) * 1000)
                _, error_code, reason = classify_gemini_error(exc)
                await record_gemini_usage(
                    status="error",
                    latency_ms=latency_ms,
                    agent="verifier_agent",
                    model_name=groq_model_used or get_active_groq_model(),
                    block_reason=reason,
                    error_code=error_code,
                )
                groq_agent_used = False

    # Guarantee MCP evaluation runs even when Groq is unconfigured, mocked, or skipped tool calls
    if "result" not in mcp_result_holder:
        mcp_result_holder["result"] = await ats_eval_fn(
            pdf_bytes=pdf_bytes if pdf_success else None,
            latex_source=latex_source,
            job_description=effective_jd,
        )

    evaluation = dict(mcp_result_holder["result"])
    ats_score = int(evaluation.get("ats_score", evaluation.get("score", 0)) or 0)
    similarity_score = int(evaluation.get("similarity_score", ats_score) or 0)

    # Combine MCP thresholds with deterministic other_checks + Groq content check
    mcp_passed = bool(evaluation.get("passed")) and (
        ats_score > ATS_SCORE_THRESHOLD and similarity_score > SIMILARITY_SCORE_THRESHOLD
    )
    # Note: do not fail purely on pdf_error when PDF compiler is offline in tests unless latex itself is invalid
    structural_issues = [
        issue for issue in other_checks["issues"] if not issue.startswith("PDF compilation failed:")
    ]
    structural_passed = len(structural_issues) == 0
    groq_content_passed = groq_critique.get("content_passed", True) if groq_critique else True
    groq_issues = [
        str(x) for x in (groq_critique.get("content_issues") or []) if isinstance(x, str) and x.strip()
    ]

    combined_passed = mcp_passed and structural_passed and bool(groq_content_passed)
    combined_issues = list(
        dict.fromkeys([*(evaluation.get("issues") or []), *structural_issues, *groq_issues])
    )

    feedback_parts: list[str] = []
    if page_count is not None and page_count > 1:
        feedback_parts.append(
            f"Resume compiled to {page_count} pages; tighten bullets and spacing to fit strictly on 1 page"
        )
    if str(evaluation.get("feedback") or "").strip():
        feedback_parts.append(str(evaluation.get("feedback") or "").strip())
    other_non_page_issues = [
        issue for issue in structural_issues if "Resume compiled to " not in issue
    ]
    if other_non_page_issues:
        feedback_parts.append(f"Other checks failed: {'; '.join(other_non_page_issues)}")
    if groq_critique.get("feedback"):
        feedback_parts.append(f"Groq verifier: {str(groq_critique['feedback']).strip()}")
    combined_feedback = " | ".join(p for p in feedback_parts if p)

    final_evals = compute_resume_evals(
        latex_source=latex_source,
        job_description=effective_jd,
        job_role=job_role,
        company=company,
        template_key=template_key,
        profile=profile,
        pdf_success=pdf_success,
        pdf_error=pdf_error if not pdf_success else "",
        ats_score=ats_score,
        similarity_score=similarity_score,
        matched_keywords=evaluation.get("matched_keywords"),
        missing_keywords=evaluation.get("missing_keywords"),
        other_checks=other_checks,
        page_count=page_count,
    )

    merged_review = {
        **evaluation,
        "passed": combined_passed,
        "ats_score": ats_score,
        "similarity_score": similarity_score,
        "page_count": page_count,
        "pdf_size_bytes": len(pdf_bytes) if pdf_bytes else 0,
        "issues": combined_issues,
        "feedback": combined_feedback,
        "other_checks": other_checks,
        "evals": final_evals,
        "can_open_in_editor": final_evals["editor_eval"]["can_open_in_editor"],
        "groq_agent_used": groq_agent_used,
        "groq_model": groq_model_used,
        "mcp_invoked_by_groq": mcp_invoked_by_groq,
    }
    return merged_review, pdf_success, pdf_bytes, pdf_error
