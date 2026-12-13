# Environment Variables, Templates & Deployment

## 1. Environment Variables (`backend/.env`)

Create `backend/.env` from [backend/.env.example](../backend/.env.example):

```env
# MongoDB (required)
MONGODB_URI=mongodb://localhost:27017
MONGODB_DB_NAME=resume_builder

# JWT (required; generate a unique 32+ character secret)
# python -c "import secrets; print(secrets.token_urlsafe(48))"
JWT_SECRET_KEY=<generated-secret>
JWT_EXPIRE_MINUTES=1440

# Gemini via LangChain (optional — deterministic fallbacks available)
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash

# Groq (repo distiller, MCP verifier, ATS auditor & PDF structuring agent — optional)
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

# Google OAuth (optional — sign-in & sign-up)
GOOGLE_CLIENT_ID=your-google-oauth-client-id
GOOGLE_CLIENT_SECRET=your-google-oauth-client-secret
# GOOGLE_OAUTH_REDIRECT_URI=http://localhost:5173/auth/google/callback

# SuperMemory (optional — semantic repository indexing & retrieval)
SUPERMEMORY_API_KEY=your-supermemory-api-key
SUPERMEMORY_BASE_URL=https://api.supermemory.ai

# Apify / LinkedIn Profile Scraper (optional — Profile -> Connect LinkedIn)
APIFY_TOKEN=your_apify_api_token_here

# LangSmith Tracing (optional)
LANGSMITH_TRACING=false
# LANGSMITH_API_KEY=your-langsmith-api-key
# LANGSMITH_PROJECT=resume-builder

# PDF / LaTeX Compiler
LATEX_BACKEND=latexonline   # or: local (requires pdflatex)
LATEX_ONLINE_URL=https://latexonline.cc/compile

# CORS Origins
ALLOWED_ORIGINS=http://localhost:5173,http://localhost:3000
DEBUG=false
```

> **Note:** `GROQ_BASE_URL` should be `https://api.groq.com` (backend settings normalize `/openai/v1` safely if appended).

---

## 2. Built-in LaTeX Templates

Defined in [backend/app/services/latex_templates.py](../backend/app/services/latex_templates.py) with compact 1-page resume geometry:

| Key | Style | Best For |
|---|---|---|
| `executive` | ATS Monochrome (Jake's Resume) | Software engineering & corporate roles |
| `modern` | Tech Minimal (monospace tags) | Startups & product teams |
| `classic` | Harvard Serif Academic | Research, ML, & finance |
| `compact` | Two-Column Dense | Senior engineers with extensive history |

---

## 3. Docker Compose & Cloud Deployment (Render + Vercel)

### Docker Compose
```bash
cp backend/.env.example backend/.env
# Edit backend/.env with your secrets and API keys
docker compose up --build
```
- Frontend: `http://localhost:3000`
- Backend API: `http://localhost:8000`

### Production (Render + Vercel)
- **Backend (Render)**: Deploy `backend/` via `backend/Dockerfile` or `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Configure `MONGODB_URI`, `MONGODB_DB_NAME`, `JWT_SECRET_KEY`, `ALLOWED_ORIGINS` (exact Vercel origin), OAuth credentials (`GITHUB_CLIENT_ID`/`SECRET`, `GOOGLE_CLIENT_ID`/`SECRET`), and optional AI/tooling keys.
- **Frontend (Vercel)**: Deploy `frontend/` (uses [frontend/vercel.json](../frontend/vercel.json) SPA rewrites for OAuth callback routes) and set `VITE_API_BASE_URL` to `<your-render-url>/api/v1`. Keep `JWT_SECRET_KEY` backend-only.
