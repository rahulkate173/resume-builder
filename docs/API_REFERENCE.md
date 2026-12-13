# API Reference

All backend routes are versioned under `/api/v1` (with `/health` and `/api/v1/health` available for health probes).

Interactive documentation when running locally (`http://localhost:8000`):
- **Swagger UI:** `http://localhost:8000/docs`
- **ReDoc:** `http://localhost:8000/redoc`

---

## Auth & Social Login (`/api/v1/auth`)

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/v1/auth/register` | Register a new user |
| `POST` | `/api/v1/auth/login` | Authenticate and return access & refresh JWTs |
| `POST` | `/api/v1/auth/refresh` | Refresh access token |
| `GET` | `/api/v1/auth/me` | Get current authenticated user |
| `GET` | `/api/v1/auth/github/config` | GitHub login OAuth availability and scope metadata |
| `POST` | `/api/v1/auth/github/start` | Start Sign in with GitHub flow |
| `POST` | `/api/v1/auth/github/callback` | Exchange GitHub login code for Resume Builder JWTs |
| `GET` | `/api/v1/auth/google/config` | Google OAuth availability metadata |
| `POST` | `/api/v1/auth/google/start` | Start Sign in with Google OAuth flow |
| `POST` | `/api/v1/auth/google/callback` | Exchange Google callback code for Resume Builder JWTs |

## GitHub OAuth Private Repos (`/api/v1/github/oauth`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/github/oauth/status` | Masked GitHub OAuth connection status, scopes, and selected repos |
| `POST` | `/api/v1/github/oauth/start` | Start repository-scoped GitHub OAuth authorization |
| `POST` | `/api/v1/github/oauth/callback` | Validate state and store encrypted OAuth token |
| `GET` | `/api/v1/github/oauth/repos` | List authorized repositories (`visibility=all\|private\|public`) |
| `PUT` | `/api/v1/github/oauth/selected-repos` | Save explicitly selected repositories for resume context |
| `POST` | `/api/v1/github/oauth/repos/context` | Fetch sanitized repository context |
| `DELETE` | `/api/v1/github/oauth/connection` | Disconnect GitHub, clear tokens/selections, and attempt remote revocation |

## Profiles & Ingestion (`/api/v1/profiles`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` / `PUT` | `/api/v1/profiles/me` | Get or update the authenticated user's profile |
| `POST` | `/api/v1/profiles/parse-resume` | Upload `.pdf` / `.txt` resume (`?apply=true&use_groq=true`) |
| `POST` | `/api/v1/profiles/github/repos` | Fetch public GitHub repositories by username |
| `POST` | `/api/v1/profiles/github/sync` | Sync & distill GitHub repositories into MongoDB + SuperMemory |
| `POST` | `/api/v1/profiles/ingest` | Run the Ingestion & Memory Orchestrator (LinkedIn + GitHub -> Canonical DB + SuperMemory) |
| `GET` | `/api/v1/profiles/linkedin/status` | Get LinkedIn Apify connection status |
| `POST` | `/api/v1/profiles/linkedin/scrape` | Scrape a single `/in/<handle>` LinkedIn URL and merge fields |
| `DELETE` | `/api/v1/profiles/linkedin/connection` | Clear LinkedIn sync state |

## Resumes & JD Orchestration (`/api/v1/resumes`, `/api/v1/jd-resume`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/resumes` | List saved resumes (paginated) |
| `POST` | `/api/v1/resumes` | Create resume and run the standard LangGraph pipeline |
| `GET` / `PUT` / `DELETE` | `/api/v1/resumes/{id}` | Retrieve, update LaTeX/fields, or delete a resume |
| `POST` | `/api/v1/resumes/{id}/duplicate` | Clone an existing resume |
| `POST` | `/api/v1/resumes/{id}/export/pdf` | Compile LaTeX and download the PDF |
| `POST` | `/api/v1/jd-resume/prepare` | Gather company intel and ranked GitHub repositories for pre-flight review |
| `POST` | `/api/v1/jd-resume/company-search` | Re-run Tavily company search for refined name/URL |
| `POST` | `/api/v1/jd-resume/generate` | Stream real-time SSE generation events (supports `enable_hitl`) |
| `POST` | `/api/v1/jd-resume/hitl/resume` | Resume a paused HITL session with user edits/approval |
| `POST` | `/api/v1/jd-resume/orchestrate` | Run the Resume Generation & LLMOps Orchestrator |
| `POST` | `/api/v1/jd-resume/orchestrate/hitl/resume` | Resume the orchestrator HITL preview loop without re-running validation |

## AI Agent Tools (`/api/v1/agents`)

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/v1/agents/rewrite-bullet` | Rewrite experience/project bullets (Gemini + fallback) |
| `POST` | `/api/v1/agents/ats-audit` | Run ATS compliance & JD match audit (Groq + fallback) |
| `POST` | `/api/v1/agents/tailor-to-jd` | JD keyword & skill gap analysis (Gemini + fallback) |
| `POST` | `/api/v1/agents/generate-summary` | Generate tailored executive summary (Gemini + fallback) |
| `GET` | `/api/v1/agents/models` | Active model configuration & availability |

## Secrets & Health (`/api/v1/secrets`, `/health`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/v1/secrets/{provider}` | Manage encrypted BYOK keys & models (`gemini`, `groq`, `supermemory`) |
| `POST` | `/api/v1/secrets/gemini/reactivate` | Clear blocked quota state and retry Gemini key |
| `GET` | `/api/v1/secrets/observability` | Query token usage, latency, and block telemetry |
| `GET` | `/api/v1/health` (and `/health`) | Database & service health probe |
