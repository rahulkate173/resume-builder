"""
backend/app/services/ats_mcp_service.py
MCP client wrapper for `@veriworkly/ats-engine-mcp` (`npx -y @veriworkly/ats-engine-mcp`).
Scores compiled resume PDFs (or extracted plain text) against a job description
and enforces ATS score > 80 and JD similarity score > 75.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
import glob
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Optional

from app.agents.fallback import fallback_ats_audit, fallback_parse_jd
from app.core.langsmith import traceable

logger = logging.getLogger(__name__)

ATS_SCORE_THRESHOLD = 80
SIMILARITY_SCORE_THRESHOLD = 75
MCP_TIMEOUT_SECONDS = 45.0


def extract_plain_text_from_latex(latex_source: str) -> str:
    """Convert LaTeX resume source into readable plain text for ATS fallback."""
    if not latex_source:
        return ""
    text = latex_source
    if "\\begin{document}" in text:
        text = text.split("\\begin{document}", 1)[1]
    if "\\end{document}" in text:
        text = text.split("\\end{document}", 1)[0]
    text = re.sub(r"(?m)%.*$", "", text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\[a-zA-Z]+\*?(\[[^\]]*\])?", " ", text)
    text = text.replace("{", " ").replace("}", " ").replace("$|$", " | ").replace("\\&", "&")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _build_feedback(
    *,
    ats_score: int,
    similarity_score: int,
    missing_keywords: list[str],
    prioritized_fixes: list[str],
    issues: list[str],
) -> str:
    parts = [
        f"ATS score: {ats_score}/100 (requires > {ATS_SCORE_THRESHOLD})",
        f"JD similarity score: {similarity_score}/100 (requires > {SIMILARITY_SCORE_THRESHOLD})",
    ]
    if missing_keywords:
        parts.append(f"Missing JD keywords: {', '.join(missing_keywords[:10])}")
    if prioritized_fixes:
        parts.append(f"Prioritized fixes: {'; '.join(prioritized_fixes[:4])}")
    elif issues:
        parts.append(f"Issues: {'; '.join(issues[:4])}")
    return ". ".join(parts)


@lru_cache(maxsize=1)
def _resolve_ats_mcp_command() -> Optional[tuple[str, list[str]]]:
    """
    Resolve `@veriworkly/ats-engine-mcp` directly to `node <dist/index.js>` when cached
    to avoid ~15s+ `npx -y` wrapper overhead on every verification turn.
    """
    node_bin = shutil.which("node")
    if node_bin:
        candidates: list[Path] = []
        # 1. Local node_modules (backend or repo root)
        here = Path(__file__).resolve()
        for parent in here.parents[:5]:
            candidates.append(parent / "node_modules" / "@veriworkly" / "ats-engine-mcp" / "dist" / "index.js")
        # 2. npm cache _npx directories
        cache_roots: list[str] = []
        for env_var in ("npm_config_cache", "NPM_CONFIG_CACHE"):
            if os.environ.get(env_var):
                cache_roots.append(os.environ[env_var])
        try:
            npm_bin = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
            if npm_bin:
                out = subprocess.check_output([npm_bin, "config", "get", "cache"], text=True, timeout=5.0).strip()
                if out and out != "undefined":
                    cache_roots.append(out)
        except Exception:
            pass
        if os.environ.get("LOCALAPPDATA"):
            cache_roots.append(os.path.join(os.environ["LOCALAPPDATA"], "npm-cache"))
        cache_roots.append(os.path.expanduser("~/.npm"))

        for root in dict.fromkeys(cache_roots):
            pattern = os.path.join(root, "_npx", "*", "node_modules", "@veriworkly", "ats-engine-mcp", "dist", "index.js")
            for match in glob.glob(pattern):
                candidates.append(Path(match))

        for entry in candidates:
            if entry.is_file():
                return node_bin, [str(entry)]

    npx_cmd = "npx.cmd" if sys.platform == "win32" else "npx"
    if shutil.which(npx_cmd) is not None:
        return npx_cmd, ["-y", "@veriworkly/ats-engine-mcp"]
    return None


async def _call_ats_engine_mcp(arguments: dict[str, Any]) -> dict[str, Any]:
    """Spawn `@veriworkly/ats-engine-mcp` via stdio MCP and invoke `check_resume`."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    resolved = _resolve_ats_mcp_command()
    if resolved is None:
        command = "npx.cmd" if sys.platform == "win32" else "npx"
        raise FileNotFoundError(f"{command} is not installed on this server")
    command, args = resolved
    server_params = StdioServerParameters(
        command=command,
        args=args,
    )

    async def _run() -> dict[str, Any]:
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool("check_resume", arguments)
                is_err = getattr(result, "is_error", None)
                if is_err is None:
                    is_err = getattr(result, "isError", False)
                if is_err:
                    err_text = " ".join(
                        getattr(item, "text", "") for item in (result.content or [])
                    ).strip()
                    raise RuntimeError(err_text or "ats-engine-mcp returned tool error.")
                structured = getattr(result, "structured_content", None)
                if structured is None:
                    structured = getattr(result, "structuredContent", None)
                if isinstance(structured, dict):
                    return structured
                for item in result.content or []:
                    raw = getattr(item, "text", "")
                    if raw.strip().startswith("{"):
                        return json.loads(raw)
                raise RuntimeError("ats-engine-mcp returned no structured content.")

    return await asyncio.wait_for(_run(), timeout=MCP_TIMEOUT_SECONDS)


def _normalize_mcp_result(data: dict[str, Any], has_jd: bool) -> dict[str, Any]:
    ats_score = int(round(float(data.get("readinessScore", 0))))
    job_info = data.get("job") if isinstance(data.get("job"), dict) else {}

    if has_jd and job_info and job_info.get("jobMatchScore") is not None:
        similarity_score = int(round(float(job_info["jobMatchScore"])))
    elif has_jd:
        similarity_score = 0
    else:
        similarity_score = ats_score

    missing_keywords = [str(k) for k in (job_info.get("missingKeywords") or []) if k]
    matched_keywords = [str(k) for k in (job_info.get("matchedKeywords") or []) if k]
    prioritized_fixes = [str(f) for f in (data.get("prioritizedFixes") or []) if f]
    failed_checks = data.get("failedChecks") or []
    issues = [
        f"{fc.get('id', 'check')}: {fc.get('fix') or fc.get('evidence') or ''}".strip(": ")
        for fc in failed_checks[:6]
        if isinstance(fc, dict)
    ]

    passed = (ats_score > ATS_SCORE_THRESHOLD) and (
        similarity_score > SIMILARITY_SCORE_THRESHOLD
    )
    feedback = (
        f"Passed ATS Engine MCP check (ATS: {ats_score}/100, Similarity: {similarity_score}/100)."
        if passed
        else _build_feedback(
            ats_score=ats_score,
            similarity_score=similarity_score,
            missing_keywords=missing_keywords,
            prioritized_fixes=prioritized_fixes,
            issues=issues,
        )
    )

    return {
        "passed": passed,
        "score": ats_score,
        "ats_score": ats_score,
        "similarity_score": similarity_score,
        "jd_match_score": similarity_score,
        "experience_relevance_score": similarity_score,
        "latex_valid": True,
        "verdict": str(data.get("verdict") or ""),
        "missing_keywords": missing_keywords,
        "matched_keywords": matched_keywords,
        "prioritized_fixes": prioritized_fixes,
        "issues": issues,
        "feedback": feedback,
        "mode": "ats_engine_mcp",
    }


def _deterministic_fallback_eval(
    *,
    latex_source: str,
    job_description: str,
    reason: str = "",
) -> dict[str, Any]:
    """Deterministic fallback if `@veriworkly/ats-engine-mcp` is unavailable."""
    ats = fallback_ats_audit(latex_source=latex_source, job_description=job_description)
    plain = extract_plain_text_from_latex(latex_source).lower()

    if job_description.strip():
        jd = fallback_parse_jd(job_description)
        req_skills = [s.lower() for s in (jd.hard_skills + jd.soft_skills)]
        jd_words = {
            w for w in re.findall(r"\b[a-z]{4,}\b", job_description.lower())
            if w not in {"with", "that", "this", "from", "will", "have", "your", "team", "work", "role", "about", "years", "experience"}
        }
        word_ratio = sum(1 for w in jd_words if w in plain) / max(len(jd_words), 1)
        if req_skills:
            matched = sum(1 for s in req_skills if s in plain)
            skill_ratio = matched / len(req_skills)
            similarity_score = int(round(max(skill_ratio, 0.55 * skill_ratio + 0.45 * word_ratio) * 100))
            missing = [s for s in req_skills if s not in plain]
        else:
            similarity_score = int(round(word_ratio * 100))
            missing = []
    else:
        similarity_score = ats.score
        missing = ats.missing_keywords

    passed = (ats.score > ATS_SCORE_THRESHOLD) and (
        similarity_score > SIMILARITY_SCORE_THRESHOLD
    )
    feedback = _build_feedback(
        ats_score=ats.score,
        similarity_score=similarity_score,
        missing_keywords=missing,
        prioritized_fixes=[f.get("fix", "") for f in ats.auto_fixes if isinstance(f, dict)],
        issues=ats.warnings,
    )
    if reason:
        feedback = f"{feedback} (MCP fallback: {reason})"

    return {
        "passed": passed,
        "score": ats.score,
        "ats_score": ats.score,
        "similarity_score": similarity_score,
        "jd_match_score": similarity_score,
        "experience_relevance_score": similarity_score,
        "latex_valid": True,
        "verdict": "strong" if passed else "needs-work",
        "missing_keywords": missing,
        "matched_keywords": [],
        "prioritized_fixes": [],
        "issues": ats.warnings,
        "feedback": feedback,
        "mode": "fallback",
    }


def _sanitize_ats_trace_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    raw_pdf = inputs.get("pdf_bytes")
    cleaned = {k: v for k, v in inputs.items() if k != "pdf_bytes"}
    cleaned["has_pdf_bytes"] = bool(raw_pdf)
    cleaned["pdf_size_bytes"] = len(raw_pdf) if isinstance(raw_pdf, (bytes, bytearray)) else 0
    return cleaned


@traceable(
    name="ats_engine_mcp_evaluate",
    run_type="tool",
    process_inputs=_sanitize_ats_trace_inputs,
)
async def evaluate_resume_with_ats_mcp(
    *,
    pdf_bytes: Optional[bytes],
    latex_source: str,
    job_description: str = "",
) -> dict[str, Any]:
    """
    Evaluate a compiled resume PDF (or extracted plain text fallback) against
    `job_description` using `@veriworkly/ats-engine-mcp`.
    Passes only when ats_score > 80 and similarity_score > 75.
    """
    has_jd = bool(job_description and job_description.strip())
    tmp_path: Optional[str] = None

    try:
        args: dict[str, Any] = {}
        if pdf_bytes:
            fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix="resume_ats_")
            with os.fdopen(fd, "wb") as handle:
                handle.write(pdf_bytes)
            args["path"] = tmp_path
        else:
            plain_text = extract_plain_text_from_latex(latex_source)
            if not plain_text:
                return _deterministic_fallback_eval(
                    latex_source=latex_source,
                    job_description=job_description,
                    reason="empty resume text",
                )
            args["text"] = plain_text[:200_000]

        if has_jd:
            args["job_text"] = job_description.strip()[:20_000]

        raw_result = await _call_ats_engine_mcp(args)
        return _normalize_mcp_result(raw_result, has_jd=has_jd)
    except Exception as exc:
        return _deterministic_fallback_eval(
            latex_source=latex_source,
            job_description=job_description,
            reason=f"{type(exc).__name__}: {str(exc)[:100]}",
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
