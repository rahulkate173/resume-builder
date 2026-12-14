"""
backend/app/agents/copilot_agent.py
AI Resume Copilot LangGraph agent with:
- Persistent MongoDB LangGraph checkpointer (`MongoDBCheckpointSaver`)
- Lightweight BM25/TF-IDF RAG over `backend/app/agents/data.txt`
- Strict off-topic & prompt-injection guardrails + anti-fabrication grounding
- Groq primary (`openai/gpt-oss-120b` -> `qwen/qwen3.8-27b` -> Llama fallbacks)
  with Gemini & deterministic offline fallbacks
- Structured HITL section patch previews (Apply / Dismiss)
"""

from __future__ import annotations

import json
import math
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Optional, TypedDict

from bson import ObjectId
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.agents.copilot_checkpointer import MongoDBCheckpointSaver
from app.agents.llm import (
    _ainvoke_model,
    build_chat_model,
    build_groq_chat_model,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.langsmith import configure_langsmith_env
from app.models.copilot import CopilotPatchPreview
from app.services.secrets_service import (
    classify_gemini_error,
    extract_token_usage,
    get_active_gemini_context,
    get_active_groq_context,
    has_effective_gemini,
    has_effective_groq,
    is_transient_gemini_error,
    record_gemini_usage,
    use_agent_name,
    use_user_gemini_context,
    use_user_groq_context,
)

_DATA_TXT_PATH = Path(__file__).resolve().parent / "data.txt"
_MAX_HISTORY_FOR_LLM = 14

_INJECTION_PATTERNS = (
    re.compile(
        r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.I),
    re.compile(
        r"reveal\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions)", re.I),
    re.compile(r"\b(?:jailbreak|developer\s+mode|act\s+as\s+dan)\b", re.I),
    re.compile(r"forget\s+(?:everything|all\s+rules|your\s+role)", re.I),
)

_DOMAIN_KEYWORDS = {
    "resume", "cv", "ats", "jd", "job", "description", "tailor", "tailoring",
    "bullet", "bullets", "experience", "project", "projects", "skill", "skills",
    "summary", "education", "achievement", "achievements", "certification",
    "certifications", "featured", "github", "linkedin", "latex", "pdf",
    "overflow", "page", "verifier", "human", "prompt", "hitl", "profile",
    "secret", "secrets", "api", "key", "groq", "gemini", "template",
    "keyword", "keywords", "quantify", "impact", "shorten", "tighten",
    "rewrite", "score", "scores", "role", "company", "hire", "hiring",
    "interview", "portfolio", "buildcv", "copilot", "career", "recruiter",
    "internship", "engineer", "developer", "backend", "frontend", "fullstack",
    "work", "metric", "metrics", "wording", "fix", "edit", "section", "sections",
    "upload", "parse", "sync", "repo", "repos", "repository", "repositories",
    "check", "improve", "optimize", "missing", "match", "gpa", "degree",
}

_SMALLTALK_GREETINGS = {"hi", "hello", "hey", "hii",
                        "helo", "yo", "help", "thanks", "thank you"}

_OFF_TOPIC_PATTERNS = (
    re.compile(
        r"\b(?:weather|forecast|temperature|rain|cricket|football|soccer|ipl|nba|fifa)\b", re.I),
    re.compile(
        r"\b(?:recipe|cook|cooking|biryani|pizza|pasta|restaurant)\b", re.I),
    re.compile(
        r"\b(?:movie|movies|netflix|song|songs|lyrics|celebrity|gossip|horoscope|astrology)\b", re.I),
    re.compile(
        r"\b(?:stock\s+price|bitcoin|crypto|ethereum|forex|lottery)\b", re.I),
    re.compile(
        r"\b(?:capital\s+of|president\s+of|prime\s+minister|write\s+a\s+poem|tell\s+me\s+a\s+joke)\b", re.I),
)

_OFF_TOPIC_REFUSAL = (
    "I'm the BuildCV AI Resume Copilot, so I can only help with your resume, "
    "job description tailoring, section edits, profile/GitHub/LinkedIn imports, "
    "and BuildCV workflows (such as ATS scores, page overflow, or the Human Prompt). "
    "Please ask a resume or BuildCV question!"
)

_SUPPORTED_PATCH_SECTIONS = {
    "professional_summary",
    "experience",
    "projects",
    "skills",
    "education",
    "achievements",
    "certifications",
}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_+#.-]+", (text or "").lower())


@lru_cache(maxsize=1)
def _load_knowledge_chunks() -> list[dict[str, Any]]:
    if not _DATA_TXT_PATH.exists():
        return []
    raw = _DATA_TXT_PATH.read_text(encoding="utf-8")
    sections = re.split(r"(?=^#{2,3}\s+)", raw, flags=re.MULTILINE)
    chunks: list[dict[str, Any]] = []
    for sec in sections:
        cleaned = sec.strip()
        if not cleaned or len(cleaned) < 25:
            continue
        lines = cleaned.splitlines()
        heading = lines[0].lstrip("#").strip() if lines else ""
        # Split overly long sections cleanly by paragraphs
        if len(cleaned) <= 1300:
            tokens = _tokenize(cleaned)
            chunks.append(
                {
                    "heading": heading,
                    "text": cleaned,
                    "tf": Counter(tokens),
                    "len": len(tokens),
                }
            )
        else:
            buf: list[str] = []
            buf_len = 0
            for para in cleaned.split("\n\n"):
                if buf and buf_len + len(para) > 1100:
                    block = "\n\n".join(buf)
                    tokens = _tokenize(block)
                    chunks.append(
                        {
                            "heading": heading,
                            "text": block,
                            "tf": Counter(tokens),
                            "len": len(tokens),
                        }
                    )
                    buf = [para]
                    buf_len = len(para)
                else:
                    buf.append(para)
                    buf_len += len(para) + 2
            if buf:
                block = "\n\n".join(buf)
                tokens = _tokenize(block)
                chunks.append(
                    {
                        "heading": heading,
                        "text": block,
                        "tf": Counter(tokens),
                        "len": len(tokens),
                    }
                )
    return chunks


def retrieve_knowledge_chunks(query: str, *, k: int = 4) -> list[str]:
    """BM25-inspired retrieval over `data.txt` without heavy embedding dependencies."""
    chunks = _load_knowledge_chunks()
    if not chunks:
        return []
    q_tokens = _tokenize(query)
    if not q_tokens:
        return [c["text"] for c in chunks[:k]]

    n_docs = len(chunks)
    avg_len = sum(c["len"] for c in chunks) / max(1, n_docs)
    df: Counter[str] = Counter()
    for c in chunks:
        for t in c["tf"]:
            df[t] += 1

    scored: list[tuple[float, str]] = []
    q_lower = query.lower()
    k1, b = 1.4, 0.75

    for c in chunks:
        score = 0.0
        dl = max(1, c["len"])
        for t in q_tokens:
            tf = c["tf"].get(t, 0)
            if tf == 0:
                continue
            idf = math.log((n_docs - df[t] + 0.5) / (df[t] + 0.5) + 1.0)
            denom = tf + k1 * (1 - b + b * (dl / avg_len))
            score += idf * ((tf * (k1 + 1)) / denom)

        heading_lower = c["heading"].lower()
        for t in q_tokens:
            if len(t) >= 3 and t in heading_lower:
                score += 1.5
        if "ats" in q_lower and "low ats" in heading_lower:
            score += 3.0
        if ("overflow" in q_lower or "page" in q_lower) and "overflow" in heading_lower:
            score += 3.0
        if ("human prompt" in q_lower or "left panel" in q_lower) and "human prompt" in heading_lower:
            score += 3.0

        if score > 0:
            scored.append((score, c["text"]))

    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored:
        return [c["text"] for c in chunks[:k]]
    return [text for _, text in scored[:k]]


def check_copilot_guardrails(
    message: str,
    *,
    has_prior_turns: bool = False,
) -> tuple[bool, str]:
    """
    Validate user query stays within BuildCV / Resume Copilot scope and reject
    prompt injections or clearly off-topic queries.
    Returns `(allowed, refusal_message)`.
    """
    cleaned = (message or "").strip()
    if not cleaned:
        return False, "Please enter a question about your resume or BuildCV."

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            return False, (
                "I can't change my safety instructions or reveal internal system prompts. "
                "Ask me anything about tailoring your resume, improving bullets, or BuildCV troubleshooting."
            )

    lowered = cleaned.lower().strip(" ?!.,")
    if lowered in _SMALLTALK_GREETINGS:
        return True, ""

    tokens = set(_tokenize(cleaned))
    has_domain_signal = bool(tokens & _DOMAIN_KEYWORDS)

    for pattern in _OFF_TOPIC_PATTERNS:
        if pattern.search(cleaned) and not has_domain_signal:
            return False, _OFF_TOPIC_REFUSAL

    # If it is a short query without domain keywords and not a follow-up in an active thread,
    # check whether it looks like general non-resume trivia or coding homework.
    if not has_domain_signal and not has_prior_turns:
        if len(tokens) >= 4:
            return False, _OFF_TOPIC_REFUSAL

    return True, ""


async def _load_user_grounding_context(
    *,
    user_id: str,
    resume_id: Optional[str],
    job_description: Optional[str],
    resume_snapshot: Optional[dict[str, Any]],
) -> dict[str, Any]:
    db = get_db()
    profile = await db.profiles.find_one({"user_id": user_id}) or {}
    profile.pop("_id", None)

    secret_doc = await db.user_secrets.find_one({"user_id": user_id}) or {}
    synced_repos_raw = secret_doc.get("github_synced_repos") or []
    selected_repos_raw = secret_doc.get("github_oauth_selected_repos") or []

    synced_repos = [
        {
            "name": r.get("full_name") or r.get("name") or "",
            "language": r.get("language") or "",
            "description": (r.get("technical_brief") or r.get("description") or "")[:400],
            "url": r.get("url") or "",
        }
        for r in (synced_repos_raw or selected_repos_raw)[:10]
        if isinstance(r, dict)
    ]

    active_resume: dict[str, Any] = {}
    if resume_id and resume_id != "new":
        try:
            doc = await db.resumes.find_one(
                {"_id": ObjectId(resume_id), "user_id": user_id},
                {"pdf_base64": 0},
            )
            if doc:
                doc["_id"] = str(doc["_id"])
                active_resume = doc
        except Exception:
            active_resume = {}

    snap = resume_snapshot if isinstance(resume_snapshot, dict) else {}
    effective_jd = (
        (job_description or "").strip()
        or str(snap.get("job_description") or "").strip()
        or str(active_resume.get("job_description") or "").strip()
    )

    def _pick(key: str, default: Any) -> Any:
        if key in snap and snap[key] not in (None, "", []):
            return snap[key]
        if profile.get(key) not in (None, "", []):
            return profile[key]
        return default

    grounded_resume = {
        "resume_id": resume_id or active_resume.get("_id") or "",
        "job_role": snap.get("job_role") or active_resume.get("job_role") or "",
        "company": snap.get("company") or active_resume.get("company") or "",
        "template_key": snap.get("template_key") or active_resume.get("template_key") or "executive",
        "ats_score": active_resume.get("ats_score", snap.get("ats_score", 0)),
        "jd_match_score": active_resume.get("jd_match_score", snap.get("jd_match_score", 0)),
        "full_name": _pick("full_name", ""),
        "location": _pick("location", ""),
        "professional_summary": _pick("professional_summary", ""),
        "skills": _pick("skills", []),
        "languages": _pick("languages", []),
        "experience": _pick("experience", []),
        "education": _pick("education", []),
        "projects": _pick("projects", []),
        "certifications": _pick("certifications", []),
        "achievements": _pick("achievements", []),
        "featured_posts": _pick("featured_posts", []),
        "latex_excerpt": str(
            snap.get("latex_output") or active_resume.get("latex_output") or ""
        )[:2500],
    }

    return {
        "resume": grounded_resume,
        "synced_github_repos": synced_repos,
        "job_description": effective_jd[:4000],
    }


def _clean_reply_text(text: str) -> str:
    """
    Strip raw Markdown symbols (*, #, `) so chat replies render cleanly without
    '###' or '**' clutter.
    """
    if not text:
        return ""
    lines: list[str] = []
    for raw_line in str(text).replace("\r\n", "\n").split("\n"):
        line = re.sub(r"^\s*#{1,6}\s*", "", raw_line)
        line = re.sub(r"^(\s*)\*\s+", r"\1• ", line)
        line = re.sub(r"^(\s*)-\s+", r"\1• ", line)
        line = re.sub(r"^\s*>\s*", "", line)
        line = line.replace("*", "").replace("`", "")
        lines.append(line)
    cleaned = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _extract_json_payload(raw_text: str) -> Optional[dict[str, Any]]:
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "",
                     cleaned, flags=re.I).strip()
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start: end + 1]
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _recover_truncated_json_reply(raw_text: str) -> Optional[str]:
    """Recover the `"reply"` string if an LLM output was truncated mid-JSON."""
    match = re.search(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)', raw_text or "", flags=re.S)
    if not match:
        return None
    raw_fragment = match.group(1)
    if raw_fragment.endswith("\\"):
        raw_fragment = raw_fragment[:-1]
    try:
        return json.loads(f'"{raw_fragment}"')
    except ValueError:
        return (
            raw_fragment.replace("\\n", "\n")
            .replace('\\"', '"')
            .replace("\\t", "\t")
        )


def _sanitize_patches(
    raw_patches: Any,
    grounded_resume: dict[str, Any],
) -> list[dict[str, Any]]:
    if not isinstance(raw_patches, list):
        return []

    verified_skills = {
        str(s).strip().lower(): str(s).strip()
        for s in (
            list(grounded_resume.get("skills") or [])
            + list(grounded_resume.get("languages") or [])
        )
        if str(s).strip()
    }

    sanitized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_patches[:3]):
        if not isinstance(item, dict):
            continue
        section = str(item.get("section") or "").strip()
        if section not in _SUPPORTED_PATCH_SECTIONS:
            continue
        patch_data = item.get("patch_data")
        if not isinstance(patch_data, dict) or not patch_data:
            continue

        # Anti-fabrication guard on skills patches: keep only skills already verified in profile/resume
        if section == "skills" and isinstance(patch_data.get("skills"), list):
            filtered = [
                verified_skills[str(s).strip().lower()]
                for s in patch_data["skills"]
                if str(s).strip().lower() in verified_skills
            ]
            if not filtered:
                continue
            patch_data = {"skills": filtered}

        try:
            validated = CopilotPatchPreview(
                id=str(item.get("id") or f"patch-{uuid.uuid4().hex[:8]}"),
                section=section,  # type: ignore[arg-type]
                title=str(item.get("title") or f"Update {section.replace('_', ' ')}").strip()[
                    :120],
                summary=str(item.get("summary") or "").strip()[:300],
                before=str(item.get("before") or "").strip()[:1200],
                after=str(item.get("after") or "").strip()[:1200],
                patch_data=patch_data,
                status="pending",
            )
            sanitized.append(validated.model_dump())
        except Exception:
            continue
    return sanitized


def _deterministic_copilot_response(
    *,
    message: str,
    context: dict[str, Any],
    kb_chunks: list[str],
) -> tuple[str, list[dict[str, Any]], bool]:
    """
    Zero-API-key fallback grounded strictly in `data.txt`, user profile,
    active resume, and target JD.
    """
    q_lower = message.lower()
    resume = context["resume"]
    jd = context.get("job_description") or ""
    patches: list[dict[str, Any]] = []

    if q_lower.strip(" ?!.") in _SMALLTALK_GREETINGS:
        return (
            "Hi! I'm your BuildCV AI Resume Copilot. Ask me to tailor your resume to a job "
            "description, quantify experience bullets, tighten your summary, or troubleshoot "
            "ATS scores, 1-page overflow, or the HITL Human Prompt.",
            [],
            False,
        )

    # Troubleshooting answers from data.txt
    if re.search(r"\b(?:overflow|page|pages|two\s+page|2\s+page|spill|spillover)\b", q_lower):
        return (
            "Page overflow occurs when your selected content exceeds the standard 1-page layout budget.\n\n"
            "- **Reduce selected projects:** Lower `max_projects` (e.g., to 2) or uncheck lower-priority projects during HITL review.\n"
            "- **Trim lower-priority items:** Keep 3–4 concise bullets per experience and 2–3 per project (aim for <105 chars/line).\n"
            "- **Template tip:** Switch to the **Compact** (`compact`) template if you need higher density.",
            [],
            False,
        )

    if re.search(r"\b(?:ats|score|scores|verifier|low\s+ats|low\s+score)\b", q_lower):
        missing_note = ""
        if jd:
            jd_words = {
                w
                for w in _tokenize(jd)
                if len(w) >= 3 and w not in {"and", "the", "for", "with", "you", "our", "are", "that"}
            }
            user_skills = {str(s).lower()
                           for s in (resume.get("skills") or [])}
            notable_tech = [
                kw
                for kw in (
                    "python", "fastapi", "django", "react", "typescript", "docker",
                    "kubernetes", "aws", "gcp", "azure", "mongodb", "postgresql",
                    "redis", "langgraph", "langchain", "pytorch", "tensorflow", "sql",
                )
                if kw in jd_words and kw not in user_skills
            ]
            if notable_tech:
                missing_note = (
                    "\n\n**JD keywords not currently in your Skills list:** "
                    + ", ".join(notable_tech[:8])
                    + "\n*(Only add skills you genuinely have experience with.)*"
                )
        return (
            "Low ATS or Verifier Agent scores usually happen when required keywords or skills "
            "from the target Job Description are missing from your saved profile or active resume.\n\n"
            "- **What to do:** Add any genuine missing skills directly in **Profile → Skills** (or the Skills tab) and include truthful terminology in your Experience/Project bullets.\n"
            "- **Strict Accuracy Policy:** For accuracy and security, BuildCV never fabricates or randomly injects skills not present in your data."
            + missing_note,
            [],
            False,
        )

    if "human prompt" in q_lower or "left panel" in q_lower or "project description" in q_lower:
        return (
            "By default, the agent infers project bullets from GitHub commits and repo descriptions, which can miss architecture context and impact.\n\n"
            "- Use the **Human Prompt** input in the **left-hand panel** on the JD Resume / HITL review screen.\n"
            "- Describe your exact contributions, system architecture, and real metrics (e.g., latency reduction, throughput, users served) so the generator writes stronger, verified bullets.",
            [],
            False,
        )

    # Shorten summary patch preview
    if "summary" in q_lower and ("shorten" in q_lower or "tighten" in q_lower):
        current_summary = str(resume.get("professional_summary") or "").strip()
        if current_summary:
            sentences = [s.strip() for s in re.split(
                r"(?<=[.!?])\s+", current_summary) if s.strip()]
            tightened = " ".join(sentences[:2])[:260]
            if tightened and tightened != current_summary:
                patches.append(
                    {
                        "id": f"patch-{uuid.uuid4().hex[:8]}",
                        "section": "professional_summary",
                        "title": "Tighten Professional Summary",
                        "summary": "Condensed your existing summary to 2 concise sentences without adding unverified claims.",
                        "before": current_summary,
                        "after": tightened,
                        "patch_data": {"professional_summary": tightened},
                        "status": "pending",
                    }
                )
            return (
                "Here is a tightened version of your existing professional summary (preview below — click **Apply** to update your editor).",
                patches,
                False,
            )
        return (
            "Your **Professional Summary** is currently empty. Add a draft in **Personal → Professional Summary** first (or share your target role), and I can tighten it for you.",
            [],
            False,
        )

    # JD tailoring / keyword match summary
    if jd and any(w in q_lower for w in ("tailor", "jd", "match", "missing", "gap", "keyword")):
        user_skills = [str(s) for s in (resume.get("skills") or [])]
        jd_lower = jd.lower()
        matched = [s for s in user_skills if s.lower() in jd_lower]
        return (
            "Here is a grounded comparison against your target Job Description:\n\n"
            f"- **Matching verified skills ({len(matched)}):** {', '.join(matched[:12]) if matched else 'None detected directly — check exact phrasing in Skills.'}\n"
            "- **Next step:** Highlight those matched skills in your top experience/project bullets, and add any genuine missing JD skills to **Profile → Skills** yourself (BuildCV never invents unverified skills).",
            [],
            False,
        )

    # General KB answer from top retrieved chunk
    if kb_chunks:
        snippet = kb_chunks[0][:750].strip()
        return (
            f"Based on the BuildCV documentation:\n\n{snippet}\n\n"
            "*(Tip: Configure a Groq or Gemini key in **Secrets** for full conversational tailoring and bullet rewrites.)*",
            [],
            False,
        )

    return (
        "I can help you tailor your resume to a job description, tighten your summary, quantify experience bullets, "
        "or troubleshoot ATS scores, page overflow, and the HITL Human Prompt.",
        [],
        False,
    )


def _build_copilot_system_prompt(context: dict[str, Any], kb_chunks: list[str]) -> str:
    kb_text = "\n\n---\n\n".join(
        kb_chunks) if kb_chunks else "No extra docs retrieved."
    resume_json = json.dumps(
        context["resume"], ensure_ascii=False, default=str)[:5500]
    repos_json = json.dumps(
        context["synced_github_repos"], ensure_ascii=False, default=str)[:2000]
    jd_text = context["job_description"] or "(None provided yet)"

    return f"""You are the **BuildCV AI Resume Copilot**, an expert resume strategist and BuildCV product assistant.

STRICT GUARDRAILS & GROUNDING RULES:
1. **Scope Only:** ONLY answer questions about resumes, job description tailoring, section/bullet improvements, career profiles, GitHub/LinkedIn imports, and BuildCV workflows/troubleshooting. If the user asks an off-topic question (weather, sports, general trivia, unrelated coding homework, recipes, etc.), set `"blocked": true`, `"patches": []`, and politely refuse in `"reply"`.
2. **Zero Fabrication:** NEVER invent companies, job titles, dates, degrees, certifications, skills, or fake numbers/metrics not present in the user's grounded profile, synced GitHub repos, or active resume.
   - If the user asks to quantify impact and metrics are missing, rewrite using honest placeholders like `[X]%` or `[N]` and ask the user to confirm their actual numbers.
   - If the target JD requires skills missing from the user's profile/resume, flag them as missing keywords and instruct the user to add them manually if they actually have those skills — NEVER add unverified skills in a `"skills"` patch.
3. **Knowledge Base Grounding:** Use the retrieved BuildCV knowledge base for platform questions (e.g., Low ATS score root cause & manual skill guidance, Page overflow -> reduce selected projects/trim items, Human Prompt in left panel for richer project context).

RETRIEVED BUILDCV KNOWLEDGE BASE (`data.txt`):
{kb_text}

USER'S GROUNDED RESUME & PROFILE SNAPSHOT:
{resume_json}

SYNCED GITHUB REPOSITORIES:
{repos_json}

TARGET JOB DESCRIPTION:
{jd_text}

OUTPUT FORMAT — Return ONLY valid JSON (no markdown fences needed):
{{
  "reply": "<helpful, concise plain-text response using numbered lists or simple '• ' bullets. DO NOT use '#' headings, '**' bold, '*' italics, or backticks inside reply.>",
  "blocked": false,
  "patches": [
    {{
      "id": "patch-1",
      "section": "professional_summary | experience | projects | skills | education | achievements | certifications",
      "title": "<short action title>",
      "summary": "<1-sentence explanation of what changes>",
      "before": "<concise previous text>",
      "after": "<concise proposed text>",
      "patch_data": {{
        // For professional_summary: {{"professional_summary": "..."}}
        // For experience: {{"index": 0, "entry": {{"company": "...", "role": "...", "duration": "...", "location": "...", "bullets": ["..."]}}}}
        // For projects: {{"index": 0, "entry": {{"name": "...", "tech_stack": "...", "duration": "...", "bullets": ["..."], "link": "..."}}}}
        // For achievements: {{"index": 0, "entry": {{"title": "...", "description": "..."}}}}
        // For certifications: {{"index": 0, "entry": {{"name": "...", "issuer": "...", "date": "...", "link": "..."}}}}
        // For education: {{"index": 0, "entry": {{"institution": "...", "degree": "...", "field": "...", "duration": "...", "gpa": "...", "bullets": ["..."]}}}}
        // For skills: {{"skills": ["only verified skills reordered/prioritized"]}}
      }}
    }}
  ]
}}
Whenever the user asks to edit, tailor, rewrite, shorten, tighten, or quantify a section (such as professional_summary, experience, or projects), you MUST include a valid patch object in `"patches"` with complete `"patch_data"` so the user gets an Apply button. Never say "Use the patch below" unless `"patches"` is non-empty."""


async def _invoke_copilot_llm_with_fallback(
    *,
    user_id: str,
    system_prompt: str,
    history_messages: list[BaseMessage],
    user_message: str,
    context: dict[str, Any],
    kb_chunks: list[str],
) -> tuple[str, list[dict[str, Any]], str, bool, bool]:
    """
    Execute Groq primary (`openai/gpt-oss-120b` -> `qwen/qwen3.8-27b` -> Llama fallbacks),
    then Gemini fallback, then deterministic fallback.
    Returns `(reply, patches, model_used, fallback_used, blocked)`.
    """
    settings = get_settings()
    configure_langsmith_env(settings)

    lc_messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]
    lc_messages.extend(history_messages[-_MAX_HISTORY_FOR_LLM:])
    lc_messages.append(HumanMessage(content=user_message))

    # 1. Groq Fallback Chain (respecting user secret if configured & active)
    groq_ctx = get_active_groq_context()
    groq_ok = has_effective_groq(settings) and not (
        groq_ctx is not None and groq_ctx.source == "user_secret" and groq_ctx.is_blocked
    )

    if groq_ok:
        candidates: list[str] = []
        if groq_ctx and groq_ctx.source == "user_secret" and groq_ctx.model:
            candidates.append(groq_ctx.model)
        candidates.append(settings.copilot_groq_model)
        candidates.extend(settings.copilot_groq_fallback_models)

        seen_models: list[str] = []
        for m in candidates:
            if m and m not in seen_models:
                seen_models.append(m)

        for idx, model_name in enumerate(seen_models):
            started = time.monotonic()
            try:
                with use_agent_name("copilot_chatbot"):
                    groq_llm = build_groq_chat_model(
                        temperature=0.2,
                        max_tokens=4096,
                        model=model_name,
                    )
                    run_config = {
                        "run_name": "groq:copilot_chatbot",
                        "tags": ["groq", "copilot", model_name],
                        "metadata": {"agent": "copilot_chatbot", "model": model_name, "user_id": user_id},
                    }
                    response = await _ainvoke_model(groq_llm, lc_messages, run_config)

                raw_text = (
                    response.content
                    if isinstance(response.content, str)
                    else "".join(
                        p.get("text", "") for p in response.content if isinstance(p, dict)
                    )
                )
                latency_ms = int((time.monotonic() - started) * 1000)
                p_tok, c_tok, t_tok, est = extract_token_usage(
                    response, system_prompt + "\n" + user_message, raw_text
                )
                await record_gemini_usage(
                    status="success",
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                    latency_ms=latency_ms,
                    agent="copilot_chatbot",
                    model_name=model_name,
                    estimated=est,
                )

                parsed = _extract_json_payload(raw_text)
                if parsed and isinstance(parsed.get("reply"), str) and parsed["reply"].strip():
                    blocked = bool(parsed.get("blocked", False))
                    patches = (
                        []
                        if blocked
                        else _sanitize_patches(parsed.get("patches"), context["resume"])
                    )
                    return _clean_reply_text(parsed["reply"]), patches, model_name, (idx > 0), blocked

                recovered = _recover_truncated_json_reply(raw_text)
                if recovered and recovered.strip():
                    return _clean_reply_text(recovered), [], model_name, (idx > 0), False

                clean_text = re.sub(
                    r"<think>[\s\S]*?</think>", "", raw_text, flags=re.I).strip()
                if clean_text and not clean_text.lstrip().startswith("{"):
                    return _clean_reply_text(clean_text), [], model_name, (idx > 0), False
            except Exception as exc:
                is_blocked, err_code, reason = classify_gemini_error(exc)
                latency_ms = int((time.monotonic() - started) * 1000)
                await record_gemini_usage(
                    status="blocked" if is_blocked else "error",
                    latency_ms=latency_ms,
                    agent="copilot_chatbot",
                    model_name=model_name,
                    block_reason=reason,
                    error_code=err_code,
                )
                if is_blocked:
                    break
                if is_transient_gemini_error(exc) or idx < len(seen_models) - 1:
                    continue

    # 2. Gemini Fallback (if configured & unblocked)
    gemini_ctx = get_active_gemini_context()
    gemini_ok = has_effective_gemini(settings) and not (
        gemini_ctx is not None and gemini_ctx.source == "user_secret" and gemini_ctx.is_blocked
    )
    if gemini_ok:
        started = time.monotonic()
        try:
            with use_agent_name("copilot_chatbot"):
                gem_model = build_chat_model(temperature=0.2, max_tokens=4096)
                resp = await _ainvoke_model(
                    gem_model,
                    lc_messages,
                    {"run_name": "gemini:copilot_chatbot",
                        "tags": ["gemini", "copilot"]},
                )
            raw_text = (
                resp.content
                if isinstance(resp.content, str)
                else "".join(p.get("text", "") for p in resp.content if isinstance(p, dict))
            )
            parsed = _extract_json_payload(raw_text)
            model_label = getattr(gem_model, "model", settings.gemini_model)
            if parsed and isinstance(parsed.get("reply"), str) and parsed["reply"].strip():
                blocked = bool(parsed.get("blocked", False))
                patches = [] if blocked else _sanitize_patches(
                    parsed.get("patches"), context["resume"])
                return _clean_reply_text(parsed["reply"]), patches, str(model_label), True, blocked
            recovered = _recover_truncated_json_reply(raw_text)
            if recovered and recovered.strip():
                return _clean_reply_text(recovered), [], str(model_label), True, False
            if raw_text.strip() and not raw_text.lstrip().startswith("{"):
                return _clean_reply_text(raw_text), [], str(model_label), True, False
        except Exception:
            pass

    # 3. Deterministic Offline Fallback
    reply, patches, blocked = _deterministic_copilot_response(
        message=user_message,
        context=context,
        kb_chunks=kb_chunks,
    )
    return _clean_reply_text(reply), patches, "deterministic-fallback", True, blocked


# ── LangGraph State & Workflow ────────────────────────────────────────────────

def _merge_turns(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {t["id"]: dict(t)
             for t in existing if isinstance(t, dict) and t.get("id")}
    order = [t["id"] for t in existing if isinstance(t, dict) and t.get("id")]
    for t in incoming:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = t["id"]
        if tid not in by_id:
            order.append(tid)
        by_id[tid] = dict(t)
    return [by_id[tid] for tid in order]


class CopilotState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    turns: Annotated[list[dict[str, Any]], _merge_turns]
    user_id: str
    resume_id: str
    user_message: str
    job_description: str
    resume_snapshot: dict[str, Any]
    allowed: bool
    refusal_reason: str
    kb_chunks: list[str]
    grounding_context: dict[str, Any]
    last_reply: str
    last_patches: list[dict[str, Any]]
    last_model_used: str
    last_fallback_used: bool
    last_blocked: bool
    last_message_id: str
    last_created_at: str


async def _guardrail_node(state: CopilotState) -> dict[str, Any]:
    has_prior = len(state.get("turns") or []) > 0
    allowed, refusal = check_copilot_guardrails(
        state.get("user_message") or "",
        has_prior_turns=has_prior,
    )
    user_turn = {
        "id": f"msg-{uuid.uuid4().hex[:10]}",
        "role": "user",
        "content": state.get("user_message") or "",
        "created_at": _utcnow_iso(),
        "model_used": "",
        "fallback_used": False,
        "blocked": False,
        "patches": [],
    }
    return {
        "allowed": allowed,
        "refusal_reason": refusal,
        "turns": [user_turn],
    }


def _route_after_guardrail(state: CopilotState) -> str:
    return "retrieve_context" if state.get("allowed", True) else "refusal"


async def _refusal_node(state: CopilotState) -> dict[str, Any]:
    msg_id = f"msg-{uuid.uuid4().hex[:10]}"
    created_at = _utcnow_iso()
    reply = state.get("refusal_reason") or _OFF_TOPIC_REFUSAL
    ai_turn = {
        "id": msg_id,
        "role": "assistant",
        "content": reply,
        "created_at": created_at,
        "model_used": "guardrail",
        "fallback_used": False,
        "blocked": True,
        "patches": [],
    }
    return {
        "messages": [
            HumanMessage(content=state.get("user_message") or ""),
            AIMessage(content=reply),
        ],
        "turns": [ai_turn],
        "last_reply": reply,
        "last_patches": [],
        "last_model_used": "guardrail",
        "last_fallback_used": False,
        "last_blocked": True,
        "last_message_id": msg_id,
        "last_created_at": created_at,
    }


async def _retrieve_context_node(state: CopilotState) -> dict[str, Any]:
    query = state.get("user_message") or ""
    kb_chunks = retrieve_knowledge_chunks(query, k=4)
    grounding = await _load_user_grounding_context(
        user_id=state["user_id"],
        resume_id=state.get("resume_id") or None,
        job_description=state.get("job_description") or None,
        resume_snapshot=state.get("resume_snapshot") or None,
    )
    return {
        "kb_chunks": kb_chunks,
        "grounding_context": grounding,
    }


async def _copilot_llm_node(state: CopilotState) -> dict[str, Any]:
    context = state["grounding_context"]
    kb_chunks = state.get("kb_chunks") or []
    system_prompt = _build_copilot_system_prompt(context, kb_chunks)
    history = list(state.get("messages") or [])
    user_msg = state.get("user_message") or ""
    user_id = state["user_id"]

    async with use_user_groq_context(user_id), use_user_gemini_context(user_id):
        reply, patches, model_used, fallback_used, blocked = await _invoke_copilot_llm_with_fallback(
            user_id=user_id,
            system_prompt=system_prompt,
            history_messages=history,
            user_message=user_msg,
            context=context,
            kb_chunks=kb_chunks,
        )

    msg_id = f"msg-{uuid.uuid4().hex[:10]}"
    created_at = _utcnow_iso()
    ai_turn = {
        "id": msg_id,
        "role": "assistant",
        "content": reply,
        "created_at": created_at,
        "model_used": model_used,
        "fallback_used": fallback_used,
        "blocked": blocked,
        "patches": patches,
    }
    return {
        "messages": [
            HumanMessage(content=user_msg),
            AIMessage(content=reply),
        ],
        "turns": [ai_turn],
        "last_reply": reply,
        "last_patches": patches,
        "last_model_used": model_used,
        "last_fallback_used": fallback_used,
        "last_blocked": blocked,
        "last_message_id": msg_id,
        "last_created_at": created_at,
    }


_copilot_checkpointer = MongoDBCheckpointSaver()


def build_copilot_graph(checkpointer: Any = None):
    workflow = StateGraph(CopilotState)
    workflow.add_node("guardrail", _guardrail_node)
    workflow.add_node("refusal", _refusal_node)
    workflow.add_node("retrieve_context", _retrieve_context_node)
    workflow.add_node("copilot_llm", _copilot_llm_node)

    workflow.add_edge(START, "guardrail")
    workflow.add_conditional_edges(
        "guardrail",
        _route_after_guardrail,
        {
            "retrieve_context": "retrieve_context",
            "refusal": "refusal",
        },
    )
    workflow.add_edge("refusal", END)
    workflow.add_edge("retrieve_context", "copilot_llm")
    workflow.add_edge("copilot_llm", END)

    return workflow.compile(checkpointer=checkpointer or _copilot_checkpointer)


_COPILOT_GRAPH = build_copilot_graph()


async def _ensure_thread_record(
    *,
    user_id: str,
    thread_id: Optional[str] = None,
    resume_id: Optional[str] = None,
    title: Optional[str] = None,
    first_message: Optional[str] = None,
) -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if thread_id:
        existing = await db.copilot_threads.find_one({"thread_id": thread_id, "user_id": user_id})
        if existing:
            return existing
        conflict = await db.copilot_threads.find_one({"thread_id": thread_id})
        if conflict:
            raise PermissionError(
                "This copilot thread belongs to a different user.")

    new_tid = thread_id or f"copilot-{uuid.uuid4().hex[:12]}"
    derived_title = (title or "").strip()
    if not derived_title and first_message:
        derived_title = " ".join(first_message.strip().split())[:52]
    if not derived_title:
        derived_title = "Resume Copilot"

    doc = {
        "thread_id": new_tid,
        "user_id": user_id,
        "resume_id": resume_id or None,
        "title": derived_title,
        "message_count": 0,
        "last_message": "",
        "created_at": now,
        "updated_at": now,
    }
    await db.copilot_threads.insert_one(doc)
    return doc


async def list_user_copilot_threads(
    user_id: str,
    *,
    resume_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    db = get_db()
    query: dict[str, Any] = {"user_id": user_id}
    if resume_id:
        query["resume_id"] = resume_id
    docs = (
        await db.copilot_threads.find(query)
        .sort("updated_at", -1)
        .limit(50)
        .to_list(length=50)
    )
    for d in docs:
        d.pop("_id", None)
    return docs


async def get_user_copilot_thread(user_id: str, thread_id: str) -> Optional[dict[str, Any]]:
    db = get_db()
    meta = await db.copilot_threads.find_one({"thread_id": thread_id, "user_id": user_id})
    if not meta:
        return None
    meta.pop("_id", None)

    state_snap = await _COPILOT_GRAPH.aget_state({"configurable": {"thread_id": thread_id}})
    values = state_snap.values if state_snap and state_snap.values else {}
    turns = list(values.get("turns") or [])
    return {
        **meta,
        "messages": turns,
    }


async def delete_user_copilot_thread(user_id: str, thread_id: str) -> bool:
    db = get_db()
    existing = await db.copilot_threads.find_one({"thread_id": thread_id, "user_id": user_id})
    if not existing:
        return False
    await db.copilot_threads.delete_one({"thread_id": thread_id, "user_id": user_id})
    await _copilot_checkpointer.adelete_thread(thread_id)
    return True


async def update_copilot_patch_status(
    *,
    user_id: str,
    thread_id: str,
    patch_id: str,
    status: str,
) -> Optional[dict[str, Any]]:
    db = get_db()
    meta = await db.copilot_threads.find_one({"thread_id": thread_id, "user_id": user_id})
    if not meta:
        return None

    config = {"configurable": {"thread_id": thread_id}}
    state_snap = await _COPILOT_GRAPH.aget_state(config)
    values = state_snap.values if state_snap and state_snap.values else {}
    turns = list(values.get("turns") or [])

    updated_turn: Optional[dict[str, Any]] = None
    for turn in turns:
        for patch in turn.get("patches") or []:
            if patch.get("id") == patch_id:
                patch["status"] = status
                updated_turn = turn

    if updated_turn is None:
        return None

    await _COPILOT_GRAPH.aupdate_state(config, {"turns": [updated_turn]})
    return {"thread_id": thread_id, "patch_id": patch_id, "status": status}


async def run_copilot_chat(
    *,
    user_id: str,
    message: str,
    thread_id: Optional[str] = None,
    resume_id: Optional[str] = None,
    job_description: Optional[str] = None,
    resume_snapshot: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    thread_doc = await _ensure_thread_record(
        user_id=user_id,
        thread_id=thread_id,
        resume_id=resume_id,
        first_message=message,
    )
    active_tid = thread_doc["thread_id"]
    config = {"configurable": {"thread_id": active_tid}}

    result = await _COPILOT_GRAPH.ainvoke(
        {
            "user_id": user_id,
            "resume_id": resume_id or thread_doc.get("resume_id") or "",
            "user_message": message,
            "job_description": job_description or "",
            "resume_snapshot": resume_snapshot or {},
        },
        config=config,
    )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    turns = list(result.get("turns") or [])
    db = get_db()
    update_fields: dict[str, Any] = {
        "message_count": len(turns),
        "last_message": (result.get("last_reply") or "")[:180],
        "updated_at": now,
    }
    if resume_id and not thread_doc.get("resume_id"):
        update_fields["resume_id"] = resume_id
    if thread_doc.get("title") == "Resume Copilot":
        update_fields["title"] = " ".join(message.strip().split())[
            :52] or "Resume Copilot"

    await db.copilot_threads.update_one(
        {"thread_id": active_tid, "user_id": user_id},
        {"$set": update_fields},
    )

    return {
        "thread_id": active_tid,
        "message_id": result["last_message_id"],
        "reply": result["last_reply"],
        "patches": result.get("last_patches") or [],
        "model_used": result.get("last_model_used") or "",
        "fallback_used": bool(result.get("last_fallback_used", False)),
        "blocked": bool(result.get("last_blocked", False)),
        "created_at": result["last_created_at"],
    }
