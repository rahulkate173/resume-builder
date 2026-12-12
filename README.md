<div align="center">

# 🧠 AI Resume Builder --> BuildCV v2

**Production-grade, decoupled full-stack resume platform powered by LangGraph multi-agent orchestration, dual-LLM routing (Gemini + Groq), MCP integrations, and live LaTeX-to-PDF compilation.**

[![CI/CD](https://github.com/rahulkate173/resume-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/rahulkate173/resume-builder/actions/workflows/ci.yml)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestrated-1C3C3C)
![MongoDB](https://img.shields.io/badge/MongoDB-Motor_Async-47A248?logo=mongodb&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-blue)

</div>

---

## ✨ Highlights

- **7-Agent JD-Tailored LangGraph Pipeline (SSE Streaming)** — Researches the target company via Tavily, distills job requirements, pulls relevant GitHub repositories via MCP/GitHub API, drafts ATS-ready LaTeX, and iteratively self-corrects via PDF compilation + `@veriworkly/ats-engine-mcp` until quality thresholds pass.
- **Dual-LLM Provider Architecture (Gemini + Groq)** — Routes LaTeX generation, JD summarization, bullet rewriting, and executive summaries through **Gemini** (with multi-model retry/fallback), while **Groq** (`qwen/qwen3.8-27b`) powers fast ATS auditing and intelligent PDF-to-profile structuring.
- **Zero-Token & Hybrid PDF Resume Import** — Extracts reading-order text (including multi-column layouts) and embedded hyperlink annotations with **PyMuPDF / pdfplumber**, then structures fields either deterministically or with **Groq AI** into your saved profile.
- **GitHub OAuth & Private Repository Context** — Sign in with GitHub (`read:user`, `user:email`) or explicitly authorize private repositories (`repo`) in Profile and JD Resume HITL, with encrypted token storage, ephemeral context extraction, and clean disconnect/revocation. See [docs/GITHUB_OAUTH.md](docs/GITHUB_OAUTH.md).
- **BYOK Encrypted Secrets & Token Observability** — Per-user Fernet-encrypted Gemini and Groq API keys with model selection, quota/block detection, key rotation, and live token/latency telemetry dashboards.
- **Deterministic Fallbacks Everywhere** — Every agent and parser degrades gracefully to deterministic heuristics so the application stays functional even offline or without API keys.

---

## 🤖 Agent Orchestration Architecture

### 1. System-Wide Multi-Agent & Provider Routing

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

### 2. LangGraph Workflows (JD-Tailored & Standard Pipelines)

#### A. 7-Agent JD-Tailored Resume Pipeline (`POST /api/v1/jd-resume/generate`)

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

#### B. Standard Resume & PDF Import Flows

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

## 🧩 Agent & Service Inventory

| Component | Module | Provider / Engine | Purpose |
|---|---|---|---|
| **JD Tailored Pipeline** | [jd_resume_pipeline.py](backend/app/agents/jd_resume_pipeline.py) | LangGraph + Gemini + Tavily + GitHub + ATS MCP | 7-stage SSE-streamed JD resume generator with self-correction loop (up to 5 iterations) |
| **Standard Pipeline** | [pipeline.py](backend/app/agents/pipeline.py) | LangGraph + Gemini + ATS MCP | Template fill, verification loop, and PDF persistence |
| **PDF Parser Agent** | [pdf_parser_agent.py](backend/app/agents/pdf_parser_agent.py) | Groq (`qwen/qwen3.8-27b`) + Deterministic Merge | Structures raw PDF text & hyperlinks into `UserProfile` JSON |
| **ATS Auditor (Agent 2)** | [ats_auditor.py](backend/app/agents/ats_auditor.py) | Groq (`ChatGroq`) + Heuristic Fallback | Scores LaTeX resumes against JDs and suggests fixes |
| **Bullet Rewriter** | [bullet_rewriter.py](backend/app/agents/bullet_rewriter.py) | Gemini (`invoke_chat`) | Rewrites bullets into quantified XYZ impact statements |
| **Summary Generator** | [summary_generator.py](backend/app/agents/summary_generator.py) | Gemini (`invoke_chat`) | Generates tailored executive summaries by seniority |
| **JD Parser** | [jd_parser.py](backend/app/agents/jd_parser.py) | Gemini (`invoke_chat`) | Extracts required skills, gaps, and match analysis |
| **LLM Router** | [llm.py](backend/app/agents/llm.py) | Gemini & Groq via LangChain | Transient retry, model fallback chain, and token telemetry |
| **Deterministic Engine** | [resume_parser_service.py](backend/app/services/resume_parser_service.py) / [fallback.py](backend/app/agents/fallback.py) | PyMuPDF + pdfplumber + Rules | Multi-column PDF parser & offline AI fallback |

---

## 🏗️ Repository Structure

```text
resume-builder/
├── backend/                          # FastAPI (Python 3.12+)
│   ├── app/
│   │   ├── main.py                   # FastAPI app factory, CORS, GZip, /health & /api/v1/health
│   │   ├── core/                     # Settings (pydantic-settings), Motor MongoDB, JWT, Fernet crypto
│   │   ├── models/                   # Pydantic v2 schemas (User, Profile, Resume, Agent, Secret)
│   │   ├── routers/                  # auth, profiles, resumes, jd_resume, agents, secrets
│   │   ├── agents/                   # LangGraph pipelines, Gemini/Groq LLM wrappers, fallbacks
│   │   └── services/                 # LaTeX templates, PDF compiler, MCP clients, Secrets, Parser
│   ├── tests/                        # 98 pytest + httpx async unit/integration tests
│   ├── .env.example                  # Backend environment template
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/                         # React 18 + Vite 5 + TypeScript + Tailwind CSS
│   ├── src/
│   │   ├── api/client.ts             # Axios client with JWT auto-refresh & typed endpoints
│   │   ├── store/                    # Zustand stores (auth, resume editor state)
│   │   ├── pages/                    # Landing, Login, Register, Dashboard, Editor,
│   │   │                             # JDResumePage, UploadResumePage, Profile, Secrets
│   │   ├── components/               # Navbar, FormEditor, AIAgentPanel, ObservabilityCharts, etc.
│   │   └── __tests__/                # Vitest + Testing Library unit tests
│   ├── nginx.conf
│   └── Dockerfile
├── docker-compose.yml                # MongoDB + Backend + Nginx Frontend stack
└── .github/workflows/ci.yml          # GitHub Actions CI/CD
```

---

## 🔐 BYOK Secrets & Observability

Users can supply their own **Gemini** and **Groq** API keys from the **Secrets** page (`/secrets`), stored encrypted with Fernet in MongoDB (`user_secrets`) and resolved per-request via async `ContextVar`s (`use_user_gemini_context` / `use_user_groq_context`):

1. **Precedence**: Per-user encrypted key (if configured and not blocked) → Server `.env` fallback key → Deterministic fallback mode.
2. **Model Selection**: Choose primary Gemini and Groq models directly in the UI; changes persist via `PATCH /api/v1/secrets/{provider}`.
3. **Observability**: Every LLM call logs prompt/completion/total tokens, latency (ms), agent name, model ID, and quota/block events, visualized on `/secrets`.

---

## 🚀 Quick Start

### Option A — Local Development

**1. Backend**
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Configure MONGODB_URI, JWT_SECRET_KEY, and optional AI keys
uvicorn app.main:app --reload --port 8000
```

**2. Frontend**
```bash
cd frontend
npm install
npm run dev
```

| Service | URL |
|---|---|
| Frontend | http://localhost:5173 |
| Backend API | http://localhost:8000 |
| Swagger UI | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| Health Check | http://localhost:8000/api/v1/health |

### Option B — Docker Compose

```bash
cp backend/.env.example backend/.env
# Edit backend/.env with your secrets and API keys
docker compose up --build
```

- **Frontend**: http://localhost:3000
- **Backend API**: http://localhost:8000

---

## ⚙️ Environment Variables

Create `backend/.env` from [backend/.env.example](backend/.env.example):

```env
# MongoDB (required)
MONGODB_URI=mongodb://localhost:27017
MONGODB_DB_NAME=resume_builder

# JWT (required; generate a unique 32+ character secret)
# python -c "import secrets; print(secrets.token_urlsafe(48))"
JWT_SECRET_KEY=<generated-secret>

# Gemini via LangChain (optional — deterministic fallbacks available)
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash

# Groq (ATS auditor & PDF structuring agent — optional)
GROQ_API_KEY=your-groq-api-key
GROQ_AGENT_MODEL=qwen/qwen3.8-27b
GROQ_BASE_URL=https://api.groq.com
GROQ_TIMEOUT_SECONDS=30

# Tavily & GitHub (optional — enriches JD-tailored pipeline)
TAVILY_API_KEY=your-tavily-api-key
GITHUB_TOKEN=your-github-personal-access-token

# GitHub OAuth (optional — sign-in & authorized private repositories)
GITHUB_CLIENT_ID=your-github-oauth-client-id
GITHUB_CLIENT_SECRET=your-github-oauth-client-secret
# GITHUB_OAUTH_REDIRECT_URI=http://localhost:5173/auth/github/callback

# LangSmith Tracing (optional)
LANGSMITH_TRACING=false
# LANGSMITH_API_KEY=your-langsmith-api-key
# LANGSMITH_PROJECT=resume-builder

# PDF / LaTeX Compiler
LATEX_BACKEND=latexonline   # or: local (requires pdflatex)
LATEX_ONLINE_URL=https://latexonline.cc/compile

# CORS Origins
ALLOWED_ORIGINS=http://localhost:5173,http://localhost:3000
```

> **Note:** `GROQ_BASE_URL` should be the origin `https://api.groq.com` (the `groq` SDK appends `/openai/v1` automatically; if `/openai/v1` is present, backend settings normalize it safely).

---

## 📋 API Reference

### Auth (`/api/v1/auth`)
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/v1/auth/register` | Register new user |
| `POST` | `/api/v1/auth/login` | Authenticate → access & refresh JWTs |
| `POST` | `/api/v1/auth/refresh` | Refresh access token |
| `GET` | `/api/v1/auth/me` | Get current authenticated user |
| `GET` | `/api/v1/auth/github/config` | Get GitHub OAuth availability and requested scope metadata |
| `POST` | `/api/v1/auth/github/start` | Start Sign in with GitHub OAuth flow |
| `POST` | `/api/v1/auth/github/callback` | Exchange GitHub login callback code for Resume Builder JWTs |

### GitHub OAuth Private Repos (`/api/v1/github/oauth`)
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/github/oauth/status` | Get masked GitHub OAuth status, scopes, and selected repos |
| `POST` | `/api/v1/github/oauth/start` | Start user-bound GitHub repository OAuth authorization |
| `POST` | `/api/v1/github/oauth/callback` | Validate state and store encrypted OAuth token |
| `GET` | `/api/v1/github/oauth/repos` | List authorized repositories (`visibility=all|private|public`) |
| `PUT` | `/api/v1/github/oauth/selected-repos` | Save explicitly selected repositories for resume context |
| `POST` | `/api/v1/github/oauth/repos/context` | Fetch ephemeral sanitized repo context (not retained in DB) |
| `DELETE` | `/api/v1/github/oauth/connection` | Disconnect GitHub, wipe token/selections, attempt remote revocation |

### Profiles (`/api/v1/profiles`)
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/profiles/me` | Get or auto-create user profile |
| `PUT` | `/api/v1/profiles/me` | Update user profile fields |
| `POST` | `/api/v1/profiles/parse-resume` | Upload `.pdf`/`.txt` resume (`?apply=true&use_groq=true`) |
| `POST` | `/api/v1/profiles/github/repos` | Fetch public GitHub repositories for import |

### Resumes & JD Pipeline (`/api/v1/resumes`, `/api/v1/jd-resume`)
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/resumes` | List resumes (paginated) |
| `POST` | `/api/v1/resumes` | Create resume + run standard LangGraph pipeline |
| `GET` | `/api/v1/resumes/{id}` | Get resume details |
| `PUT` | `/api/v1/resumes/{id}` | Update resume content / LaTeX |
| `DELETE` | `/api/v1/resumes/{id}` | Delete resume |
| `POST` | `/api/v1/resumes/{id}/duplicate` | Clone an existing resume |
| `POST` | `/api/v1/resumes/{id}/export/pdf` | Compile and download PDF |
| `POST` | `/api/v1/jd-resume/generate` | Run 7-agent JD pipeline with real-time SSE stream |

### AI Agents (`/api/v1/agents`)
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/v1/agents/rewrite-bullet` | XYZ formula bullet rewriter (Gemini) |
| `POST` | `/api/v1/agents/ats-audit` | ATS compliance & JD audit (Groq + fallback) |
| `POST` | `/api/v1/agents/tailor-to-jd` | JD keyword gap analysis (Gemini) |
| `POST` | `/api/v1/agents/generate-summary` | Tailored executive summary (Gemini) |
| `GET` | `/api/v1/agents/models` | Active model configuration & availability |

### Secrets & Health (`/api/v1/secrets`, `/health`)
| Method | Endpoint | Description |
|---|---|---|
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/v1/secrets/gemini` | Manage encrypted Gemini API key & model |
| `POST` | `/api/v1/secrets/gemini/reactivate` | Clear blocked state and retry Gemini key |
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/v1/secrets/groq` | Manage encrypted Groq API key & model |
| `GET` | `/api/v1/secrets/observability` | Query token consumption, latency, and block logs |
| `GET` | `/api/v1/health` (and `/health`) | Database & AI availability health check |

---

## 🎨 LaTeX Templates

| Key | Style | Best For |
|---|---|---|
| `executive` | ATS Monochrome (Jake's Resume) | Software engineering & corporate roles |
| `modern` | Tech Minimal (monospace tags) | Startups & product teams |
| `classic` | Harvard Serif Academic | Research, ML, & finance |
| `compact` | Two-Column Dense | Senior engineers with extensive history |

---

## 🧪 Testing & Typechecking

**Backend**
```bash
backend/.venv/Scripts/python.exe -m pytest backend/tests -v
```

**Frontend**
```bash
cd frontend
npm test -- --run
npx tsc --noEmit
```

---

## ☁️ Deployment (Render + Vercel)

- **Backend (Render)**: Deploy `backend/` using `backend/Dockerfile` or `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Configure `MONGODB_URI`, `MONGODB_DB_NAME`, `JWT_SECRET_KEY`, `ALLOWED_ORIGINS` (e.g. `https://your-app.vercel.app`), and optional AI keys.
- **Frontend (Vercel)**: Deploy `frontend/` and set `VITE_API_BASE_URL` to your Render API base ending in `/api/v1` (e.g. `https://your-service.onrender.com/api/v1`). Keep `JWT_SECRET_KEY` backend-only.

---

## 📦 Tech Stack

| Layer | Technology |
|---|---|
| Backend | FastAPI 0.115 · Python 3.12 · Pydantic v2 |
| Database | MongoDB 7 · Motor 3 (async) |
| Auth & Crypto | JWT (`PyJWT`) · bcrypt · Fernet encryption |
| AI Orchestration | LangGraph 1.2 · LangChain · Gemini · Groq (`qwen/qwen3.8-27b`) · Tavily |
| MCP Tooling | `@veriworkly/ats-engine-mcp` · GitHub MCP |
| PDF & LaTeX | PyMuPDF (`fitz`) · pdfplumber · `latexonline.cc` / `pdflatex` |
| Frontend | React 18 · Vite 5 · TypeScript 5 · Tailwind CSS 3 · Zustand 5 |
| Testing | pytest-asyncio · Vitest · Testing Library |
| CI/CD & Infra | GitHub Actions · Docker · Docker Compose · Nginx |

---

## 📄 License

MIT © 2024–2026 Rahul Kate
