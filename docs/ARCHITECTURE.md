# Agent Orchestration & System Architecture

> 🗺️ **Interactive Architecture Diagram (Figma FigJam):** [Resume Builder — Agentic Graph Architecture](https://www.figma.com/board/oKlIiLZrbSVScOXG30GQ67/Resume-Builder-%E2%80%94-Agentic-Graph-Architecture?node-id=0-1&t=PJGGrK6oipRLK9Xd-1)

![System Flow Diagram](../assests/system-flow-diagram.png)

---

## 1. System-Wide Multi-Agent & Provider Routing

```mermaid
flowchart TB
    subgraph Client ["React 18 and Vite Frontend"]
        UI_UP["UploadResumePage and Profile"]
        UI_JD["JDResumePage SSE Stream"]
        UI_ED["Editor and AIAgentPanel"]
        UI_SEC["Secrets and Observability"]
    end

    subgraph API ["FastAPI Backend API v1"]
        R_PROF["POST profiles parse-resume"]
        R_JD["POST jd-resume generate"]
        R_RES["CRUD resumes and export pdf"]
        R_AGT["POST agents copilot"]
        R_SEC["CRUD secrets and observability"]
    end

    subgraph Context ["Per-User Key Resolution and Telemetry"]
        CTX_G["use_user_gemini_context"]
        CTX_Q["use_user_groq_context"]
        OBS[("MongoDB user_secrets and usage_events")]
    end

    subgraph Providers ["LLM and Tooling Layer"]
        GEM["Gemini via LangChain - 3.5-flash fallback chain"]
        GROQ["Groq via langchain_groq - qwen3.8-27b fallback chain"]
        TAV["Tavily Web Search"]
        GH["GitHub MCP and REST API"]
        ATS["ATS Engine MCP Scorer"]
        PDF["PyMuPDF, pdfplumber, and LaTeX Compiler"]
        DET["Deterministic Heuristic Fallbacks"]
    end

    UI_UP --> R_PROF
    UI_JD --> R_JD
    UI_ED --> R_RES
    UI_ED --> R_AGT
    UI_SEC --> R_SEC

    R_PROF --> CTX_Q
    R_JD --> CTX_G
    R_RES --> CTX_G
    R_AGT --> CTX_G
    R_AGT --> CTX_Q
    R_SEC --> OBS

    CTX_G --> GEM
    CTX_Q --> GROQ
    CTX_G -.-> DET
    CTX_Q -.-> DET

    R_PROF --> PDF
    R_JD --> TAV
    R_JD --> GH
    R_JD --> ATS
    R_RES --> ATS
    R_RES --> PDF
```

---

## 2. LangGraph Workflows

### A. Ingestion & Memory Orchestrator (`POST /api/v1/profiles/ingest`)

Implemented in [ingestion_orchestrator.py](../backend/app/agents/ingestion_orchestrator.py):

1. `auth_and_sync_verification` — Checks `db.profiles` and GitHub OAuth / token context (without storing raw tokens in graph state), ingests LinkedIn import/profile items (partial-failure tolerant), fetches GitHub repo metadata/manifests/READMEs, and persists sanitized payloads to `raw_repo_artifacts`.
2. `repository_filter_and_deduplicator` — Filters archived/fork/zero-size noise repositories, applies `pushed_at` / SuperMemory delta checks, and strips README badges/boilerplate.
3. `project_evidence_extractor` — Distills verifiable architecture, tech stack, metrics, and user contributions via Groq (`distill_repo_brief_with_groq`).
4. `project_normalizer_and_enricher` — Normalizes tech taxonomy & date ranges and deduplicates overlapping GitHub and LinkedIn projects.
5. `embedding_and_memory_indexer` — Idempotently dual-writes chunks into SuperMemory (`upsert_repo_memory`) and structured `CanonicalProjectRecord` documents into `canonical_projects`.

### B. 7-Agent JD-Tailored Resume Pipeline (`POST /api/v1/jd-resume/generate`)

```mermaid
flowchart LR
    S_IN(["Input: Role, Company, JD, Profile"]) --> TPL["1. select_template - executive, modern, classic, compact"]
    TPL --> WEB["2. web_search - Tavily Company Intel"]
    WEB --> SUM["3. summary - Gemini JD Distiller"]
    SUM --> PROF["4. profile - Essential Profile Extractor"]
    PROF --> GH["5. github - GitHub MCP Top Repo Picker"]
    GH --> GEN["6. generate - Gemini LaTeX Writer"]
    GEN --> REV["7. review - LaTeX Check, PDF Compile, ATS MCP"]

    REV -->|"Passed ATS 80, Similarity 75, or 5 loops"| COMP["compile_pdf - latexonline.cc or pdflatex"]
    REV -->|"Needs improvement with feedback"| GEN

    COMP --> DB["persist - MongoDB LaTeX, PDF, Scores"]
    DB --> S_OUT(["Output: SSE done and resume_id"])
```

### C. Resume Generation & LLMOps Orchestrator (`POST /api/v1/jd-resume/orchestrate`)

Implemented in [resume_orchestrator.py](../backend/app/agents/resume_orchestrator.py):

- `input_and_profile_validation` — Checks `canonical_projects` and profile completeness; halts early with `NEEDS_PROFILE_SYNC` if missing/stale.
- `jd_requirement_analyzer` -> `StructuredRequirements` (`must_have_skills`, `nice_to_have_skills`, `seniority`, `domain`, `ats_keywords`).
- Parallel fan-out: `company_context_researcher` (Tavily) || `supermemory_retriever` (SuperMemory + `canonical_projects` fallback) -> `project_relevance_ranker`.
- `evidence_and_claim_validator` -> `resume_planner_and_section_selector` -> `llm_router_and_prompt_manager` -> `resume_content_writer`.
- `independent_factual_verifier` -> `template_renderer_and_latex_builder` -> `pdf_compiler_and_text_extractor` -> `one_page_and_layout_validator` (strict 1-page PyMuPDF check) -> `ats_compatibility_verifier` (`@veriworkly/ats-engine-mcp` + Groq) -> bounded `revision_controller` -> `llmops_telemetry_and_evaluation` -> `versioning_and_export_service` -> `resume_preview_and_approval` (HITL `interrupt` routing directly to `project_relevance_ranker` or `resume_content_writer`).

### D. Standard Resume & PDF Import Flows

```mermaid
flowchart LR
    subgraph Std ["Standard Resume Pipeline"]
        S1["select_template"] --> S2["generate via Gemini"]
        S2 --> S3["verify via ATS MCP and PDF"]
        S3 -->|"Retry up to 5x"| S2
        S3 -->|"Passed or max iterations"| S4["finalize in MongoDB"]
    end

    subgraph Parse ["PDF Profile Import"]
        P1["PyMuPDF and pdfplumber Text and Links"] --> P2{"use_groq enabled"}
        P2 -->|"Yes"| P3["GroqPdfParserAgent qwen3.8-27b"]
        P3 --> P4["Merge missing fields from Deterministic Parser"]
        P2 -->|"No"| P5["Deterministic Column-Aware Parser"]
        P4 --> P6["Normalized UserProfile"]
        P5 --> P6
    end
```

---

## 3. Agent & Service Inventory

| Component | Module | Provider / Engine | Purpose |
|---|---|---|---|
| **JD Tailored Pipeline** | [jd_resume_pipeline.py](../backend/app/agents/jd_resume_pipeline.py) | LangGraph + Gemini + Tavily + GitHub + ATS MCP | SSE-streamed JD resume generator with HITL & self-correction loop |
| **Ingestion & Memory Orchestrator** | [ingestion_orchestrator.py](../backend/app/agents/ingestion_orchestrator.py) | LangGraph + Groq + SuperMemory + MongoDB | End-to-end profile, LinkedIn & GitHub extraction, deduplication & dual-write indexer |
| **Resume & LLMOps Orchestrator** | [resume_orchestrator.py](../backend/app/agents/resume_orchestrator.py) | LangGraph + Gemini + Groq MCP + PyMuPDF | Profile validation gate, parallel context/memory retrieval, factual check, 1-page gate & HITL |
| **Standard Pipeline** | [pipeline.py](../backend/app/agents/pipeline.py) | LangGraph + Gemini + ATS MCP | Template fill, verification loop, and PDF persistence |
| **PDF Parser Agent** | [pdf_parser_agent.py](../backend/app/agents/pdf_parser_agent.py) | Groq (`qwen/qwen3.8-27b`) + Deterministic Merge | Structures raw PDF text & hyperlinks into `UserProfile` JSON |
| **ATS Auditor & Verifier** | [verifier_agent.py](../backend/app/agents/verifier_agent.py) / [ats_auditor.py](../backend/app/agents/ats_auditor.py) | Groq + `@veriworkly/ats-engine-mcp` + Fallback | Scores LaTeX/PDF resumes against JDs, checks 1-page layout, and returns revision feedback |
| **Bullet Rewriter** | [bullet_rewriter.py](../backend/app/agents/bullet_rewriter.py) | Gemini (`invoke_chat`) | Rewrites bullets into quantified XYZ impact statements |
| **Summary Generator** | [summary_generator.py](../backend/app/agents/summary_generator.py) | Gemini (`invoke_chat`) | Generates tailored executive summaries by seniority |
| **JD Parser** | [jd_parser.py](../backend/app/agents/jd_parser.py) | Gemini (`invoke_chat`) | Extracts required skills, gaps, and match analysis |
| **LLM Router** | [llm.py](../backend/app/agents/llm.py) | Gemini & Groq via LangChain | Transient retry, model fallback chain, and token telemetry |
| **LinkedIn Scraper Service** | [linkedin_scraper_service.py](../backend/app/services/linkedin_scraper_service.py) | Apify (`harvestapi/linkedin-profile-scraper`) | Validates single LinkedIn URLs, scrapes resume sections, caches, and merges into `UserProfile` |
| **Deterministic Engine** | [resume_parser_service.py](../backend/app/services/resume_parser_service.py) / [fallback.py](../backend/app/agents/fallback.py) | PyMuPDF + pdfplumber + Rules | Multi-column PDF parser & offline AI fallback |

---

## 4. Repository Structure

```text
resume-builder/
├── backend/                          # FastAPI (Python 3.12+)
│   ├── app/
│   │   ├── main.py                   # FastAPI app factory, CORS, GZip, /health & /api/v1/health
│   │   ├── core/                     # Settings (pydantic-settings), Motor MongoDB, JWT, Fernet crypto, LangSmith
│   │   ├── models/                   # Pydantic v2 schemas (User, Profile, Resume, Agent, Secret, OAuth)
│   │   ├── routers/                  # auth, github_oauth, google_oauth, profiles, resumes, jd_resume, agents, secrets
│   │   ├── agents/                   # LangGraph pipelines & orchestrators, Gemini/Groq wrappers, fallbacks
│   │   └── services/                 # LaTeX templates, PDF compiler, MCP clients, SuperMemory, LinkedIn scraper, Secrets
│   ├── tests/                        # Pytest + httpx async unit/integration suites (141 tests)
│   ├── .env.example                  # Backend environment template
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/                         # React 18 + Vite 5 + TypeScript + Tailwind CSS
│   ├── src/
│   │   ├── api/client.ts             # Axios client with JWT auto-refresh & typed endpoints
│   │   ├── store/                    # Zustand stores (auth, resume editor state)
│   │   ├── pages/                    # Landing, Login, Register, Dashboard, Editor,
│   │   │                             # JDResumePage, UploadResumePage, Profile, Secrets
│   │   ├── components/               # Navbar, FormEditor, LinkedInConnectPanel, AIAgentPanel, ObservabilityCharts, etc.
│   │   └── __tests__/                # Vitest + Testing Library unit tests (11 test files, 30 tests)
│   ├── nginx.conf
│   ├── vercel.json                   # Vercel SPA routing rewrites
│   └── Dockerfile
├── linkedin_scraper/                 # Standalone LinkedIn Profile Scraper module (FastAPI + Streamlit + Apify)
│   ├── backend/                      # Apify client, profile mapper, URL validator, pytest suite
│   ├── frontend/                     # Streamlit exploration UI
│   ├── EXAMPLE_dataset_linkedin-profile-scraper.json
│   ├── .env.example                  # APIFY_TOKEN template
│   └── README.md
├── docs/                             # Documentation guides
├── assests/                          # Architecture diagrams & OAuth proof images
├── CONTRIBUTE.md                     # Contribution workflow, coding standards & PR guide
├── docker-compose.yml                # MongoDB + Backend + Nginx Frontend stack
└── .github/workflows/ci.yml          # GitHub Actions CI/CD
```
