"""
backend/app/agents/template_generator_agent.py

Groq-backed Template Generator Agent:
Converts a user-provided resume screenshot (PNG/JPG/WEBP), PDF file, or copied
resume text/HTML/LaTeX into a self-contained, compilable pdflatex resume template,
auto-repairs LaTeX compilation errors via Groq, and generates a sample PDF +
WebP thumbnail preview.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from io import BytesIO
import json
import logging
import re
import time
from typing import Any, Optional

import pymupdf
from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.llm import (
    compute_exponential_backoff,
    invoke_groq_chat,
)
from app.core.config import get_settings
from app.core.langsmith import configure_langsmith_env
from app.services.latex_templates import get_template
from app.services.pdf_service import compile_latex_to_pdf, validate_latex
from app.services.secrets_service import (
    GroqKeyBlockedError,
    classify_gemini_error,
    extract_token_usage,
    get_active_groq_context,
    get_effective_groq_api_key,
    has_effective_groq,
    is_transient_groq_error,
    record_gemini_usage,
    use_agent_name,
    use_user_groq_context,
)
from app.services.template_loader import is_self_contained_latex

logger = logging.getLogger(__name__)

_VISION_GROQ_MODELS = (
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*?(?=\{|\\documentclass)", re.DOTALL | re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_LATEX_FENCE_RE = re.compile(r"```(?:latex|tex)?\s*(\\documentclass.*?\\end\{document\})\s*```", re.DOTALL | re.IGNORECASE)
_DOC_CLASS_RE = re.compile(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", re.IGNORECASE)
_STRAY_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")

_DEFAULT_RESUME_MACROS = r"""
\providecommand{\resumeItem}[1]{\item\small{#1}}
\providecommand{\resumeSubheading}[4]{%
  \item
  \begin{tabular*}{0.97\textwidth}[t]{@{}p{0.73\textwidth}@{\extracolsep{\fill}}r@{}}
    \textbf{#1} & #2 \\
    \textit{\small #3} & \textit{\small #4} \\
  \end{tabular*}\vspace{1pt}%
}
\providecommand{\resumeProjectHeading}[2]{%
  \item
  \begin{tabular*}{0.97\textwidth}[t]{@{}p{0.78\textwidth}@{\extracolsep{\fill}}r@{}}
    \small #1 & #2 \\
  \end{tabular*}\vspace{1pt}%
}
\providecommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}, topsep=1pt, itemsep=2pt, parsep=0pt, partopsep=0pt]}
\providecommand{\resumeSubHeadingListEnd}{\end{itemize}\vspace{1pt}}
\providecommand{\resumeItemListStart}{\begin{itemize}[leftmargin=0.18in, topsep=1pt, itemsep=0pt, parsep=0pt, partopsep=0pt]}
\providecommand{\resumeItemListEnd}{\end{itemize}\vspace{1pt}}
"""

_SAMPLE_PROFILE: dict[str, Any] = {
    "full_name": "Alex Morgan",
    "email": "alex.morgan@example.com",
    "phone": "+1 (415) 555-0192",
    "location": "San Francisco, CA",
    "linkedin": "https://linkedin.com/in/alexmorgan",
    "github": "https://github.com/alexmorgan",
    "portfolio": "https://alexmorgan.dev",
    "professional_summary": (
        "Staff Software Engineer with 7+ years building low-latency distributed systems, "
        "cloud APIs, and AI-powered developer tools."
    ),
    "skills": [
        "Python", "TypeScript", "Go", "FastAPI", "React",
        "PostgreSQL", "Redis", "Docker", "Kubernetes", "AWS",
    ],
    "languages": ["Python", "TypeScript", "Go", "Rust", "SQL"],
    "education": [
        {
            "institution": "University of California, Berkeley",
            "degree": "B.S.",
            "field": "Electrical Engineering & Computer Science",
            "duration": "2015 – 2019",
            "gpa": "3.9/4.0",
        }
    ],
    "experience": [
        {
            "company": "Stripe",
            "role": "Staff Backend Engineer",
            "duration": "2022 – Present",
            "location": "San Francisco, CA",
            "bullets": [
                "Reduced p99 payment API latency by 42% across distributed Go and Python services.",
                "Architected idempotent ledger pipeline handling 18k requests/min with 99.99% SLA.",
            ],
        },
        {
            "company": "Vercel",
            "role": "Senior Software Engineer",
            "duration": "2019 – 2022",
            "location": "Remote",
            "bullets": [
                "Built edge build cache invalidation cutting median deployment time by 35%.",
                "Led migration of telemetry ingestion pipeline to Rust and ClickHouse.",
            ],
        },
    ],
    "projects": [
        {
            "name": "Distributed Job Queue",
            "tech_stack": "Rust, Redis, gRPC",
            "duration": "2024",
            "bullets": [
                "Implemented deterministic work-stealing scheduler with sub-5ms dispatch overhead.",
            ],
        }
    ],
    "certifications": [
        {"name": "AWS Solutions Architect", "issuer": "Amazon Web Services", "date": "2023"}
    ],
    "achievements": [
        {"title": "Open Source Maintainer", "description": "3.4k+ GitHub stars on async Python tooling"}
    ],
}


class TemplateGenerationError(RuntimeError):
    """Raised when template generation cannot proceed (e.g. missing key, bad input)."""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class GeneratedTemplateResult:
    name: str
    label: str
    description: str
    tag: str
    tags: list[str]
    documentclass: str
    latex_source: str
    sample_latex: str
    model_used: str
    compiled_ok: bool
    compile_error: str = ""
    pdf_bytes: Optional[bytes] = None
    thumbnail_bytes: Optional[bytes] = None
    source_type: str = "text"
    extra_notes: dict[str, Any] = field(default_factory=dict)


_SYSTEM_PROMPT = """\
You are an expert LaTeX Resume Architect. Convert the provided resume reference
(screenshot image, PDF layout/text, or copied resume text/code) into a clean,
production-ready, self-contained pdflatex resume template.

Return ONLY a single valid JSON object with this exact schema:
{
  "name": "<short 2-5 word template name, e.g. Clean Navy Two-Column>",
  "description": "<1 concise sentence describing visual layout, fonts, colors, and best role fit>",
  "tag": "<1-2 word badge, e.g. Two-Column, Minimal, Academic, Modern, Classic>",
  "tags": ["<tag1>", "<tag2>", "<tag3>"],
  "latex_source": "<complete self-contained compilable pdflatex document>"
}

Strict LaTeX rules for `latex_source`:
1. Replicate the visual layout, column structure (1-column or 2-column via multicol/tabularx/minipage),
   header alignment, divider lines, accent colors (via \\usepackage{xcolor} + \\definecolor),
   font family (e.g. lmodern, mathptmx, helvet, palatino), spacing, and section ordering
   of the reference resume as faithfully as possible.
2. MUST use `\\documentclass[...]{article}` (or `extarticle`) and ONLY standard TeX Live packages:
   fullpage, geometry, titlesec, xcolor, enumitem, hyperref, tabularx, multicol, array,
   lmodern, mathptmx, helvet, fontenc, babel, fancyhdr, paracol.
3. NEVER use `\\includegraphics`, `\\photo`, external `.cls`/`.sty` files, XeLaTeX/LuaLaTeX-only
   packages (fontspec), or `\\input{...}` (except `\\input{glyphtounicode}`).
4. MUST include these placeholder tokens so the resume builder can populate candidate data:
   - `{{NAME}}`, `{{PHONE}}`, `{{EMAIL}}`, `{{LINKEDIN}}`, `{{GITHUB}}`, `{{EXTRA_LINKS}}`
   - `{{PROFESSIONAL_SUMMARY_SECTION}}`
   - `{{EDUCATION_ENTRIES}}`
   - `{{EXPERIENCE_ENTRIES}}`
   - `{{PROJECT_ENTRIES}}`
   - `{{SKILLS}}`, `{{LANGUAGES}}`
   - `{{CERTIFICATIONS_SECTION}}`, `{{ACHIEVEMENTS_SECTION}}`
5. Because `{{EDUCATION_ENTRIES}}`, `{{EXPERIENCE_ENTRIES}}`, and `{{PROJECT_ENTRIES}}` expand using
   `\\resumeSubheading{...}{...}{...}{...}`, `\\resumeProjectHeading{...}{...}`,
   `\\resumeItemListStart`, `\\resumeItem{...}`, and `\\resumeItemListEnd` inside `\\begin{itemize}...\\end{itemize}`,
   you MUST define `\\resumeSubheading`, `\\resumeProjectHeading`, `\\resumeItem`, `\\resumeSubHeadingListStart`,
   `\\resumeSubHeadingListEnd`, `\\resumeItemListStart`, and `\\resumeItemListEnd` in the preamble and wrap
   `{{EDUCATION_ENTRIES}}`, `{{EXPERIENCE_ENTRIES}}`, `{{PROJECT_ENTRIES}}` inside
   `\\resumeSubHeadingListStart ... \\resumeSubHeadingListEnd`!
   Customize the styling inside those macros (fonts, colors, rules, columns) to match the reference design!
6. Output ONLY valid JSON — no markdown fences around the JSON, no commentary outside JSON.
"""

_REPAIR_SYSTEM_PROMPT = """\
You are a LaTeX debugging specialist. Fix the pdflatex compilation error in the provided
resume template while preserving its visual design and all `{{PLACEHOLDER}}` tokens.
Return ONLY the complete corrected LaTeX code starting with `\\documentclass` and ending with `\\end{document}` (no markdown fences, no commentary).
"""


def _normalize_image_for_vision(image_bytes: bytes, max_dim: int = 1600) -> tuple[str, str]:
    """Validate and resize an image in memory, returning `(base64_str, mime_type)`."""
    from PIL import Image

    try:
        with Image.open(BytesIO(image_bytes)) as img:
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            if max(img.width, img.height) > max_dim:
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            buf = BytesIO()
            img.save(buf, format="JPEG", quality=88, optimize=True)
            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            return encoded, "image/jpeg"
    except Exception as exc:
        raise TemplateGenerationError(
            f"Unsupported or corrupted image file: {exc}",
            status_code=400,
        ) from exc


def _extract_pdf_visual_and_text(pdf_bytes: bytes) -> tuple[bytes, str, str]:
    """Extract page-1 PNG bytes, text content, and font/color layout hints from a PDF."""
    doc = None
    pix = None
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if doc.page_count < 1:
            raise TemplateGenerationError("Uploaded PDF has no pages.", status_code=400)

        page = doc.load_page(0)
        pix = page.get_pixmap(dpi=144, alpha=False)
        png_bytes = pix.tobytes("png")

        pages_text: list[str] = []
        for idx in range(min(2, doc.page_count)):
            pages_text.append(doc.load_page(idx).get_text("text"))
        extracted_text = "\n".join(pages_text).strip()

        # Collect lightweight layout hints (fonts, sizes, accent colors) from page 1 spans
        fonts: set[str] = set()
        sizes: set[float] = set()
        colors: set[str] = set()
        try:
            blocks = page.get_text("dict").get("blocks", [])
            for block in blocks:
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        fname = str(span.get("font") or "").strip()
                        if fname:
                            fonts.add(fname)
                        fsize = span.get("size")
                        if isinstance(fsize, (int, float)):
                            sizes.add(round(float(fsize), 1))
                        col = span.get("color")
                        if isinstance(col, int) and col not in (0, 0xFFFFFF):
                            colors.add(f"#{col:06X}")
        except Exception:
            pass

        hints_parts: list[str] = []
        if fonts:
            hints_parts.append(f"PDF Fonts: {', '.join(sorted(fonts)[:8])}")
        if sizes:
            hints_parts.append(f"Font sizes (pt): {', '.join(str(s) for s in sorted(sizes, reverse=True)[:8])}")
        if colors:
            hints_parts.append(f"Accent hex colors detected: {', '.join(sorted(colors)[:6])}")
        layout_hints = " | ".join(hints_parts)
        return png_bytes, extracted_text, layout_hints
    except TemplateGenerationError:
        raise
    except Exception as exc:
        raise TemplateGenerationError(
            f"Could not read uploaded PDF: {exc}",
            status_code=400,
        ) from exc
    finally:
        pix = None
        if doc is not None:
            doc.close()


def _strip_thinking(raw: str) -> str:
    text = _THINK_BLOCK_RE.sub("", raw or "").strip()
    text = _UNCLOSED_THINK_RE.sub("", text).strip()
    return text


def _extract_template_payload(raw: str, fallback_name: str = "") -> dict[str, Any]:
    """Parse Groq JSON output (or gracefully unwrap raw LaTeX if JSON was omitted)."""
    cleaned = _strip_thinking(raw)

    # 1. Try fenced JSON
    m = _JSON_FENCE_RE.search(cleaned)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict) and obj.get("latex_source"):
                return obj
        except json.JSONDecodeError:
            pass

    # 2. Scan for JSON object using raw_decode
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(cleaned, idx)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("latex_source"):
            return obj

    # 3. Fallback: Groq returned raw LaTeX directly
    m_tex = _LATEX_FENCE_RE.search(cleaned)
    latex_candidate = m_tex.group(1).strip() if m_tex else cleaned
    if "\\documentclass" in latex_candidate and "\\end{document}" in latex_candidate:
        start = latex_candidate.find("\\documentclass")
        end = latex_candidate.rfind("\\end{document}") + len("\\end{document}")
        latex_candidate = latex_candidate[start:end].strip()
        return {
            "name": fallback_name or "Custom Groq Template",
            "description": "Custom LaTeX resume template generated from your reference.",
            "tag": "Custom",
            "tags": ["Custom", "LaTeX"],
            "latex_source": latex_candidate,
        }

    raise ValueError("Groq response did not contain valid template JSON or LaTeX source.")


def _ensure_macro_definitions(latex_source: str) -> str:
    """Ensure standard resume macros exist if placeholders use them."""
    uses_macros = any(
        tok in latex_source
        for tok in ("{{EXPERIENCE_ENTRIES}}", "{{EDUCATION_ENTRIES}}", "{{PROJECT_ENTRIES}}", "\\resumeSubheading")
    )
    if not uses_macros or "\\newcommand{\\resumeSubheading}" in latex_source or "\\providecommand{\\resumeSubheading}" in latex_source:
        return latex_source

    if "\\begin{document}" in latex_source:
        idx = latex_source.find("\\begin{document}")
        return latex_source[:idx] + _DEFAULT_RESUME_MACROS + "\n" + latex_source[idx:]
    return latex_source


def _validate_template_structure(latex_source: str) -> bool:
    """Validate LaTeX template structure (allows {{PLACEHOLDER}} tokens)."""
    if (
        "\\documentclass" not in latex_source
        or "\\begin{document}" not in latex_source
        or "\\end{document}" not in latex_source
    ):
        return False
    depth = 0
    for ch in latex_source:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if depth < 0:
            return False
    return depth == 0


def _sanitize_latex_template(raw_latex: str) -> str:
    """Normalize fences and guarantee self-contained structure."""
    text = _strip_thinking(raw_latex)
    text = re.sub(r"^```(?:latex|tex)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text).strip()

    if "\\documentclass" in text and "\\end{document}" in text:
        start = text.find("\\documentclass")
        end = text.rfind("\\end{document}") + len("\\end{document}")
        text = text[start:end].strip()

    text = _ensure_macro_definitions(text)

    if not is_self_contained_latex(text):
        # Preserve styling hints if non-standard class leaked in, else wrap safely
        if not _validate_template_structure(text):
            return get_template("executive")
    return text


def render_sample_latex_from_template(latex_template: str) -> str:
    """Populate `{{PLACEHOLDER}}` tokens with realistic sample data so pdflatex compiles cleanly."""
    from app.agents.jd_resume_pipeline import (
        _escape_latex,
        _fmt_achievements,
        _fmt_certifications,
        _fmt_edu,
        _fmt_exp,
        _fmt_extra_links,
        _fmt_profile_section,
        _fmt_proj,
    )

    prepared = _ensure_macro_definitions(latex_template)
    replacements = {
        "{{NAME}}": _escape_latex(_SAMPLE_PROFILE["full_name"]),
        "{{PHONE}}": _escape_latex(_SAMPLE_PROFILE["phone"]),
        "{{EMAIL}}": _escape_latex(_SAMPLE_PROFILE["email"]),
        "{{LINKEDIN}}": _SAMPLE_PROFILE["linkedin"],
        "{{GITHUB}}": _SAMPLE_PROFILE["github"],
        "{{EXTRA_LINKS}}": _fmt_extra_links(_SAMPLE_PROFILE),
        "{{PROFESSIONAL_SUMMARY_SECTION}}": _fmt_profile_section(
            "Professional Summary", [_SAMPLE_PROFILE["professional_summary"]]
        ),
        "{{SKILLS}}": ", ".join(_SAMPLE_PROFILE["skills"]),
        "{{LANGUAGES}}": ", ".join(_SAMPLE_PROFILE["languages"]),
        "{{EDUCATION_ENTRIES}}": _fmt_edu(_SAMPLE_PROFILE["education"]),
        "{{EXPERIENCE_ENTRIES}}": _fmt_exp(_SAMPLE_PROFILE["experience"]),
        "{{PROJECT_ENTRIES}}": _fmt_proj(_SAMPLE_PROFILE["projects"]),
        "{{CERTIFICATIONS_SECTION}}": _fmt_certifications(_SAMPLE_PROFILE["certifications"]),
        "{{ACHIEVEMENTS_SECTION}}": _fmt_achievements(_SAMPLE_PROFILE["achievements"]),
        "{{COMPETITIVE_SECTION}}": "",
    }
    out = prepared
    for key, val in replacements.items():
        out = out.replace(key, val)
    # Remove any unrecognized {{TOKEN}} so unescaped underscores never break pdflatex
    out = _STRAY_PLACEHOLDER_RE.sub("", out)
    return out


def _render_fallback_thumbnail_from_latex(
    name: str,
    description: str,
    source_image_bytes: Optional[bytes] = None,
) -> bytes:
    """Create a lightweight WebP thumbnail when online LaTeX compilation is unavailable."""
    from PIL import Image
    from app.routers.templates import _encode_pil_image_to_webp

    if source_image_bytes:
        try:
            with Image.open(BytesIO(source_image_bytes)) as img:
                return _encode_pil_image_to_webp(img, max_width=520, quality=76)
        except Exception:
            pass

    doc = pymupdf.open()
    pix = None
    try:
        page = doc.new_page(width=612, height=792)
        accent = (0.14, 0.38, 0.85)
        page.insert_text((44, 58), "ALEX MORGAN", fontname="helv", fontsize=21, color=accent)
        page.insert_text(
            (44, 76),
            "Staff Software Engineer  |  alex.morgan@example.com  |  github.com/alexmorgan",
            fontname="helv",
            fontsize=9.2,
            color=(0.35, 0.37, 0.42),
        )
        page.draw_line((44, 86), (568, 86), color=accent, width=1.4)
        page.insert_text((44, 112), f"TEMPLATE: {name[:48].upper()}", fontname="helv", fontsize=10, color=accent)
        page.insert_text((44, 130), (description or "Custom LaTeX template")[:92], fontname="helv", fontsize=8.8, color=(0.25, 0.28, 0.32))
        page.insert_text((44, 162), "EXPERIENCE", fontname="helv", fontsize=10.5, color=accent)
        page.draw_line((44, 166), (568, 166), color=(0.75, 0.78, 0.82), width=0.6)
        page.insert_text((44, 184), "Stripe — Staff Backend Engineer (2022–Present)", fontname="helv", fontsize=9.2, color=(0.12, 0.14, 0.18))
        page.insert_text((44, 198), "• Reduced p99 payment API latency by 42% across Go and Python services.", fontname="helv", fontsize=8.6, color=(0.28, 0.30, 0.35))
        page.insert_text((44, 224), "EDUCATION", fontname="helv", fontsize=10.5, color=accent)
        page.draw_line((44, 228), (568, 228), color=(0.75, 0.78, 0.82), width=0.6)
        page.insert_text((44, 246), "UC Berkeley — B.S. in EECS (GPA 3.9/4.0)", fontname="helv", fontsize=9.0, color=(0.12, 0.14, 0.18))
        pix = page.get_pixmap(dpi=120, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        try:
            return _encode_pil_image_to_webp(img, max_width=520, quality=76)
        finally:
            img.close()
    finally:
        pix = None
        doc.close()


def _candidate_vision_models(preferred: Optional[str]) -> list[str]:
    ordered: list[str] = []
    if preferred:
        low = preferred.lower()
        if "llama-4" in low or "vision" in low:
            ordered.append(preferred)
    for model in _VISION_GROQ_MODELS:
        if model not in ordered:
            ordered.append(model)
    return ordered


async def _invoke_groq_vision_chat(
    system_prompt: str,
    user_text: str,
    *,
    image_b64: str,
    image_mime: str,
    agent_name: str = "template_generator",
) -> tuple[str, str]:
    """Call Groq multimodal vision models with backoff retries; returns `(text, model_used)`."""
    from langchain_groq import ChatGroq

    ctx = get_active_groq_context()
    if ctx is not None and ctx.source == "user_secret" and ctx.is_blocked:
        raise GroqKeyBlockedError(
            ctx.block_reason
            or "Your Groq API key is blocked or quota is exhausted. Update your API key in Secrets."
        )

    settings = get_settings()
    configure_langsmith_env(settings)
    api_key = get_effective_groq_api_key(settings)
    if not api_key:
        raise TemplateGenerationError(
            "Groq API key is not configured. Add your Groq API key in Secrets to generate templates from screenshots.",
            status_code=400,
        )

    base_url = str(getattr(settings, "groq_base_url", "https://api.groq.com")).strip().rstrip("/")
    if base_url.lower().endswith("/openai/v1"):
        base_url = base_url[: -len("/openai/v1")]

    preferred = ctx.model if ctx and ctx.model else settings.groq_agent_model
    models = _candidate_vision_models(preferred)
    base_delay = max(0.0, float(getattr(settings, "groq_retry_base_delay_seconds", 1.5)))
    max_delay = max(base_delay, float(getattr(settings, "groq_retry_max_delay_seconds", 24.0)))
    timeout_secs = float(getattr(settings, "groq_timeout_seconds", 30.0)) + 15.0

    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(
            content=[
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{image_mime};base64,{image_b64}"},
                },
            ]
        ),
    ]

    started = time.monotonic()
    last_exc: Optional[Exception] = None

    for model_name in models:
        for attempt in range(1, 3):
            try:
                chat = ChatGroq(
                    groq_api_key=api_key,
                    model_name=model_name,
                    base_url=base_url or "https://api.groq.com",
                    temperature=0.15,
                    max_tokens=4096,
                    max_retries=0,
                    timeout=timeout_secs,
                )
                response = await asyncio.wait_for(chat.ainvoke(messages), timeout=timeout_secs + 5.0)
                content = response.content
                if isinstance(content, list):
                    content = "".join(
                        part.get("text", "") for part in content if isinstance(part, dict)
                    )
                text = str(content or "").strip()
                if not text:
                    raise RuntimeError("Groq vision model returned empty content.")

                prompt_tokens, completion_tokens, total_tokens, estimated = extract_token_usage(
                    response,
                    f"{system_prompt}\n{user_text}",
                    text,
                )
                await record_gemini_usage(
                    status="success",
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    agent=agent_name,
                    model_name=model_name,
                    estimated=estimated,
                )
                return text, model_name
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "[TPL-GEN] groq vision failed model=%s attempt=%d err=%s",
                    model_name,
                    attempt,
                    str(exc)[:180],
                )
                transient = is_transient_groq_error(exc)
                is_blocked, error_code, reason = classify_gemini_error(exc)
                if is_blocked and not transient:
                    await record_gemini_usage(
                        status="blocked",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        agent=agent_name,
                        model_name=model_name,
                        block_reason=reason,
                        error_code=error_code,
                    )
                    raise GroqKeyBlockedError(reason) from exc

                if transient and attempt < 2:
                    delay = compute_exponential_backoff(attempt, base_delay, max_delay, exc)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                break

    assert last_exc is not None
    raise last_exc


def _infer_documentclass(latex_source: str) -> str:
    match = _DOC_CLASS_RE.search(latex_source or "")
    return match.group(1).strip() if match else "article"


async def compile_and_thumbnail_template(
    latex_source: str,
    *,
    name: str,
    description: str,
    fallback_image_bytes: Optional[bytes] = None,
) -> tuple[str, bool, str, Optional[bytes], bytes]:
    """Compile a template's sample rendering to PDF and WebP thumbnail (with safe fallback)."""
    from app.routers.templates import _render_pdf_page1_thumbnail

    sample_latex = render_sample_latex_from_template(latex_source)
    compiled_ok, pdf_bytes, compile_err = await compile_latex_to_pdf(sample_latex)
    thumbnail_bytes: Optional[bytes] = None
    if compiled_ok and pdf_bytes:
        rendered = _render_pdf_page1_thumbnail(pdf_bytes)
        if rendered is not None:
            thumbnail_bytes = rendered[0]

    if thumbnail_bytes is None:
        thumbnail_bytes = _render_fallback_thumbnail_from_latex(
            name=name,
            description=description,
            source_image_bytes=fallback_image_bytes,
        )

    return sample_latex, bool(compiled_ok and pdf_bytes), compile_err, pdf_bytes, thumbnail_bytes


async def generate_latex_template_with_groq(
    *,
    user_id: Optional[str] = None,
    source_type: str = "text",
    image_bytes: Optional[bytes] = None,
    image_mime: str = "image/png",
    pdf_bytes: Optional[bytes] = None,
    pasted_text: str = "",
    template_name: str = "",
    style_notes: str = "",
    compile_preview: bool = True,
) -> GeneratedTemplateResult:
    """
    Use the Groq Agent (multimodal vision for screenshots/PDFs, text models for
    copied resume text) to generate a custom LaTeX template, auto-repair any
    compilation errors, and build a PDF + WebP thumbnail preview.
    """
    settings = get_settings()
    cleaned_text = (pasted_text or "").strip()
    cleaned_name = (template_name or "").strip()
    cleaned_notes = (style_notes or "").strip()

    vision_image_bytes: Optional[bytes] = None
    extracted_pdf_text = ""
    layout_hints = ""

    if pdf_bytes:
        source_type = "pdf"
        vision_image_bytes, extracted_pdf_text, layout_hints = _extract_pdf_visual_and_text(pdf_bytes)
    elif image_bytes:
        source_type = "screenshot"
        vision_image_bytes = image_bytes

    combined_text = cleaned_text or extracted_pdf_text
    if not vision_image_bytes and not combined_text:
        raise TemplateGenerationError(
            "Please upload a resume screenshot/PDF or paste copied resume text or LaTeX.",
            status_code=400,
        )

    # Fast-path: user pasted complete valid LaTeX directly without Groq needed
    direct_latex_input = (
        not vision_image_bytes
        and "\\documentclass" in combined_text
        and "\\begin{document}" in combined_text
        and "\\end{document}" in combined_text
    )

    async with use_user_groq_context(user_id):
        groq_available = has_effective_groq(settings)
        model_used = "direct-latex"
        payload: dict[str, Any]

        if direct_latex_input and not groq_available:
            latex_source = _sanitize_latex_template(combined_text)
            payload = {
                "name": cleaned_name or "Custom LaTeX Template",
                "description": cleaned_notes or "Custom LaTeX resume template imported by user.",
                "tag": "Custom",
                "tags": ["Custom", "LaTeX"],
                "latex_source": latex_source,
            }
        else:
            if not groq_available:
                raise TemplateGenerationError(
                    "Groq API key is not configured. Add your Groq API key in Secrets to convert resume screenshots or text into LaTeX.",
                    status_code=400,
                )

            prompt_sections: list[str] = []
            if cleaned_name:
                prompt_sections.append(f"Preferred Template Name: {cleaned_name}")
            if cleaned_notes:
                prompt_sections.append(f"User Style / Layout Notes: {cleaned_notes}")
            if layout_hints:
                prompt_sections.append(f"Detected PDF Styling Hints: {layout_hints}")
            if combined_text:
                prompt_sections.append(
                    f"Reference Resume Text / Code:\n\"\"\"\n{combined_text[:7000]}\n\"\"\""
                )
            if vision_image_bytes:
                prompt_sections.append(
                    "Inspect the attached resume image carefully (header alignment, columns, colors, "
                    "typography, horizontal rules, section order, bullet styling) and generate a faithful "
                    "self-contained pdflatex template JSON."
                )
            else:
                prompt_sections.append(
                    "Analyze the reference resume structure and generate a faithful self-contained pdflatex template JSON."
                )

            user_prompt = "\n\n".join(prompt_sections)
            raw_output = ""

            if vision_image_bytes is not None:
                image_b64, normalized_mime = _normalize_image_for_vision(vision_image_bytes)
                try:
                    raw_output, model_used = await _invoke_groq_vision_chat(
                        _SYSTEM_PROMPT,
                        user_prompt,
                        image_b64=image_b64,
                        image_mime=normalized_mime,
                    )
                except GroqKeyBlockedError:
                    raise
                except Exception as vision_exc:
                    if not combined_text and not cleaned_notes:
                        raise TemplateGenerationError(
                            f"Groq vision could not analyze the screenshot: {vision_exc}",
                            status_code=502,
                        ) from vision_exc
                    logger.warning(
                        "[TPL-GEN] vision failed (%s); falling back to text Groq agent",
                        vision_exc,
                    )

            if not raw_output:
                with use_agent_name("template_generator"):
                    raw_output = await invoke_groq_chat(
                        _SYSTEM_PROMPT,
                        user_prompt,
                        temperature=0.2,
                        max_tokens=4096,
                        agent_name="template_generator",
                    )
                ctx = get_active_groq_context()
                model_used = (ctx.model if ctx and ctx.model else settings.groq_agent_model) or "groq"

            try:
                payload = _extract_template_payload(raw_output, fallback_name=cleaned_name)
            except Exception as exc:
                raise TemplateGenerationError(
                    f"Groq agent could not produce valid template JSON: {exc}",
                    status_code=502,
                ) from exc

        final_name = (cleaned_name or str(payload.get("name") or "Custom Resume Template")).strip()[:80]
        final_label = final_name[:36]
        final_desc = str(
            payload.get("description")
            or cleaned_notes
            or "Custom LaTeX resume template created with Groq."
        ).strip()[:280]
        raw_tags = payload.get("tags") if isinstance(payload.get("tags"), list) else []
        final_tags = [str(t).strip()[:24] for t in raw_tags if str(t).strip()][:5]
        if "Custom" not in final_tags:
            final_tags = ["Custom", *final_tags][:5]
        final_tag = str(payload.get("tag") or (final_tags[1] if len(final_tags) > 1 else "Custom")).strip()[:20]

        latex_source = _sanitize_latex_template(str(payload.get("latex_source") or ""))
        documentclass = _infer_documentclass(latex_source)

        sample_latex = render_sample_latex_from_template(latex_source)
        compiled_ok = False
        compile_err = ""
        pdf_out: Optional[bytes] = None
        thumb_out: Optional[bytes] = None

        if compile_preview:
            for repair_round in range(3):
                sample_latex, compiled_ok, compile_err, pdf_out, thumb_out = (
                    await compile_and_thumbnail_template(
                        latex_source,
                        name=final_name,
                        description=final_desc,
                        fallback_image_bytes=vision_image_bytes,
                    )
                )
                if compiled_ok or not groq_available or repair_round >= 2:
                    break
                # Only auto-repair actual LaTeX syntax errors, not upstream timeouts
                if "timed out" in compile_err.lower() and "pdflatex exit" not in compile_err.lower():
                    break
                try:
                    repair_prompt = (
                        f"pdflatex error:\n{compile_err[:800]}\n\n"
                        f"Template LaTeX to fix:\n```latex\n{latex_source}\n```"
                    )
                    with use_agent_name("template_generator_repair"):
                        repaired = await invoke_groq_chat(
                            _REPAIR_SYSTEM_PROMPT,
                            repair_prompt,
                            temperature=0.1,
                            max_tokens=4096,
                            agent_name="template_generator_repair",
                        )
                    candidate = _sanitize_latex_template(repaired)
                    if _validate_template_structure(candidate):
                        latex_source = candidate
                        documentclass = _infer_documentclass(latex_source)
                except Exception as repair_exc:
                    logger.debug("[TPL-GEN] repair round %d failed: %s", repair_round, repair_exc)
                    break
        else:
            thumb_out = _render_fallback_thumbnail_from_latex(
                name=final_name,
                description=final_desc,
                source_image_bytes=vision_image_bytes,
            )

        return GeneratedTemplateResult(
            name=final_name,
            label=final_label,
            description=final_desc,
            tag=final_tag,
            tags=final_tags,
            documentclass=documentclass,
            latex_source=latex_source,
            sample_latex=sample_latex,
            model_used=model_used,
            compiled_ok=compiled_ok,
            compile_error=compile_err,
            pdf_bytes=pdf_out,
            thumbnail_bytes=thumb_out,
            source_type=source_type,
        )
