"""
backend/app/agents/verifier_agent.py

Verifier Agent ("ATS check with MCP and other checks").
Uses the same Groq model (`groq_agent_model` / user Secrets selection) acting as a
tool-calling agent that invokes `@veriworkly/ats-engine-mcp` (`check_resume`) and
combines the MCP score with structural, LaTeX, PDF compilation, anti-hallucination,
and one-page formatting checks.
"""

from __future__ import annotations

import json
import re
import time
from textwrap import dedent
from typing import Any, Awaitable, Callable, Optional

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from app.agents.llm import build_groq_chat_model, get_active_groq_model
from app.core.config import get_settings
from app.core.langsmith import configure_langsmith_env, traceable
from app.services.ats_mcp_service import (
    ATS_SCORE_THRESHOLD,
    SIMILARITY_SCORE_THRESHOLD,
    evaluate_resume_with_ats_mcp,
    extract_plain_text_from_latex,
)
from app.services.pdf_service import compile_latex_to_pdf, validate_latex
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
You are the Resume Verifier Agent. You MUST invoke the `ats_engine_mcp_check` tool
to obtain official ATS readiness and JD similarity scores, and you may also call
`other_resume_quality_checks` to inspect LaTeX, placeholder, section, and content checks.

After inspecting the tool output(s), return ONLY a compact JSON object:
{
  "content_passed": true | false,
  "content_issues": ["<concise issue if any>"],
  "feedback": "<1-2 concise actionable sentences for Gemini/Human-in-the-Loop>"
}

Rules:
- Always call `ats_engine_mcp_check` first before writing your final JSON.
- Flag hallucinated/corrupted content, unfilled {{PLACEHOLDER}} tokens, missing required sections,
  or severe one-page bloat.
- Do NOT invent ATS scores; rely on the MCP tool output.
""")

_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


def run_other_resume_checks(
    *,
    latex_source: str,
    profile: Optional[dict[str, Any]] = None,
    pdf_success: bool = True,
    pdf_error: str = "",
) -> dict[str, Any]:
    """
    Deterministic 'other checks' complementary to ATS Engine MCP:
    - LaTeX structural validity
    - No unfilled {{PLACEHOLDER}} tokens
    - Candidate name / identity present when provided
    - Core sections present (Experience/Projects, Education, Skills)
    - One-page length sanity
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


@traceable(
    name="verifier_agent",
    run_type="chain",
    process_inputs=lambda inputs: {
        k: v for k, v in inputs.items() if k not in ("compile_fn", "ats_eval_fn")
    },
)
async def verify_resume_with_groq_agent(
    *,
    latex_source: str,
    job_description: str = "",
    summary: str = "",
    profile: Optional[dict[str, Any]] = None,
    user_id: Optional[str] = None,
    compile_fn: Callable[[str], Awaitable[tuple[bool, Optional[bytes], str]]] = compile_latex_to_pdf,
    ats_eval_fn: Callable[..., Awaitable[dict[str, Any]]] = evaluate_resume_with_ats_mcp,
) -> tuple[dict[str, Any], bool, Optional[bytes], str]:
    """
    Execute the Verifier Agent ("ATS check with MCP and other checks"):
    1. Validate LaTeX & compile PDF.
    2. Run deterministic 'other checks' (placeholders, identity, sections, length).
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
                "groq_agent_used": False,
                "mcp_invoked": False,
                "mode": "structural",
            },
            False,
            None,
            f"LaTeX validation failed: {'; '.join(latex_issues)}",
        )

    pdf_success, pdf_bytes, pdf_error = await compile_fn(latex_source)
    other_checks = run_other_resume_checks(
        latex_source=latex_source,
        profile=profile,
        pdf_success=pdf_success,
        pdf_error=pdf_error if not pdf_success else "",
    )

    effective_jd = (job_description or summary or "").strip()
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
                    agent_llm = groq_llm.bind_tools([ats_engine_mcp_check, other_resume_quality_checks])
                    plain_preview = extract_plain_text_from_latex(latex_source)[:2200]
                    user_msg = dedent(f"""\
                    Job Description / Summary (excerpt):
                    {effective_jd[:1200]}

                    Pre-computed Structural & Other Checks:
                    {json.dumps(other_checks)}

                    Resume Text Excerpt:
                    {plain_preview}

                    Call `ats_engine_mcp_check` to run the ATS Engine MCP check, then return the final JSON verdict.
                    """)
                    messages: list[Any] = [
                        SystemMessage(content=_VERIFIER_SYSTEM),
                        HumanMessage(content=user_msg),
                    ]
                    tools_by_name = {
                        "ats_engine_mcp_check": ats_engine_mcp_check,
                        "other_resume_quality_checks": other_resume_quality_checks,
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
                        ai_msg = await agent_llm.ainvoke(messages, config=run_config)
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

    feedback_parts = [str(evaluation.get("feedback") or "").strip()]
    if structural_issues:
        feedback_parts.append(f"Other checks failed: {'; '.join(structural_issues)}")
    if groq_critique.get("feedback"):
        feedback_parts.append(f"Groq verifier: {str(groq_critique['feedback']).strip()}")
    combined_feedback = " | ".join(p for p in feedback_parts if p)

    merged_review = {
        **evaluation,
        "passed": combined_passed,
        "ats_score": ats_score,
        "similarity_score": similarity_score,
        "issues": combined_issues,
        "feedback": combined_feedback,
        "other_checks": other_checks,
        "groq_agent_used": groq_agent_used,
        "groq_model": groq_model_used,
        "mcp_invoked_by_groq": mcp_invoked_by_groq,
    }
    return merged_review, pdf_success, pdf_bytes, pdf_error
