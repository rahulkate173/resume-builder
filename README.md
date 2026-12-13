<div align="center">

# 🧠 AI Resume Builder — BuildCV v2

**Build tailored, ATS-optimized 1-page technical resumes in minutes from your uploaded resume, GitHub repositories, LinkedIn profile, and any target job description.**

[![CI/CD](https://github.com/rahulkate173/resume-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/rahulkate173/resume-builder/actions/workflows/ci.yml)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestrated-1C3C3C)
![MongoDB](https://img.shields.io/badge/MongoDB-Motor_Async-47A248?logo=mongodb&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-blue)

<br />

[![Open Live App](https://img.shields.io/badge/Live_Demo-resume--builder--rho--sooty.vercel.app-000000?style=for-the-badge&logo=vercel&logoColor=white)](https://resume-builder-rho-sooty.vercel.app)

</div>

---

### 📸 Preview

<div align="center">

| System Flow | GitHub OAuth & Verification | UI Workspace Preview |
|---|---|---|
| ![System Flow Diagram](assests/system-flow-diagram.png) | ![GitHub OAuth Proof](assests/github-oauth-proof.png) | *UI workspace screenshots coming soon — add captures under `assests/`* |

</div>

---

## ✨ What BuildCV Does

- **Tailored JD-to-Resume Generation** — Paste a job title, company, and job description to automatically research company context, match your strongest projects, generate a strict 1-page LaTeX PDF resume, and inspect live progress via real-time streaming.
- **Interactive Review & Human-in-the-Loop Editing** — Review selected projects, work experience, skills, and ATS verification scores before or after generation, request targeted revisions, and export polished PDFs across 4 templates (`executive`, `modern`, `classic`, `compact`).
- **One-Click Profile Import (PDF, GitHub & LinkedIn)** — Upload an existing `.pdf`/`.txt` resume, sync public or OAuth-authorized private GitHub repositories, or import profile sections from a LinkedIn `/in/<username>` URL.
- **In-Editor AI Copilot & ATS Scoring** — Rewrite bullets into quantified impact statements, generate role-matched summaries, and run ATS compatibility audits against any job description.
- **Bring Your Own Keys (BYOK) & Offline Fallbacks** — Supply encrypted personal Gemini, Groq, and SuperMemory API keys with usage observability, or run cleanly offline with built-in deterministic fallbacks.

---

## 📚 Documentation

All detailed architecture diagrams, orchestrator design, API references, security details, and deployment guides live in [`docs/`](docs/):

| Guide | Description |
|---|---|
| [Architecture & Orchestration](docs/ARCHITECTURE.md) | System Mermaid diagrams, Ingestion & Resume LangGraph orchestrators, Figma board, and repository layout |
| [GitHub OAuth Guide](docs/GITHUB_OAUTH.md) | Sign-in & private repository OAuth scopes, state validation, and token revocation |
| [LinkedIn Import Guide](docs/LINKEDIN_IMPORT.md) | Apify-powered LinkedIn profile import & standalone `linkedin_scraper/` setup |
| [API Reference](docs/API_REFERENCE.md) | `/api/v1` endpoints, Swagger UI (`/docs`), and ReDoc (`/redoc`) |
| [BYOK Security & Observability](docs/BYOK_SECURITY.md) | Fernet encryption, per-user key resolution precedence, and token/latency telemetry |
| [Environment & Deployment](docs/DEPLOYMENT.md) | Full `.env` reference, Docker Compose, and Render + Vercel deployment |

> 🗺️ **Interactive Architecture Diagram:** [View in Figma FigJam](https://www.figma.com/board/oKlIiLZrbSVScOXG30GQ67/Resume-Builder-%E2%80%94-Agentic-Graph-Architecture?node-id=0-1&t=PJGGrK6oipRLK9Xd-1)

---

## 🚀 Quick Start (Run Locally)

### Prerequisites
- Python **3.12+**
- Node.js **18+**
- MongoDB (local or MongoDB Atlas URI)

### 1. Start the Backend
```bash
cd backend
python -m venv .venv

# Activate virtual environment:
# Windows (PowerShell): .\.venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
```

Edit `backend/.env` and set at minimum `MONGODB_URI`, `MONGODB_DB_NAME`, and `JWT_SECRET_KEY` (generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Optional keys (`GEMINI_API_KEY`, `GROQ_API_KEY`, `TAVILY_API_KEY`, `SUPERMEMORY_API_KEY`, `APIFY_TOKEN`, OAuth credentials) enable live AI/search/import features — see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

```bash
uvicorn app.main:app --reload --port 8000
```

### 2. Start the Frontend
```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** in your browser (API docs at **http://localhost:8000/docs**).

### Alternative: Run with Docker Compose
```bash
cp backend/.env.example backend/.env
# Configure MONGODB_URI, JWT_SECRET_KEY, and optional API keys in backend/.env
docker compose up --build
```
Frontend: **http://localhost:3000** · Backend API: **http://localhost:8000**

---

## 🧪 Running Tests

**Backend (`pytest`)**
```bash
# From repo root (Windows)
backend\.venv\Scripts\python.exe -m pytest backend/tests -v

# macOS / Linux
backend/.venv/bin/python -m pytest backend/tests -v
```
*(Uses an automatic in-memory fallback if local MongoDB is not running.)*

**Frontend (`Vitest` & TypeScript)**
```bash
cd frontend
npm test -- --run
npx tsc --noEmit
npm run build
```

---

## 📦 Tech Stack

| Layer | Technology |
|---|---|
| Backend | FastAPI · Python 3.12 · MongoDB (Motor) · Pydantic v2 |
| AI & Tooling | LangGraph · Gemini · Groq · Tavily · SuperMemory · `@veriworkly/ats-engine-mcp` |
| Parsing & PDF | PyMuPDF · pdfplumber · LaTeX (`latexonline.cc` / `pdflatex`) · Apify LinkedIn Scraper |
| Frontend | React 18 · TypeScript · Vite 5 · Tailwind CSS · Zustand |

---

## 🤝 Contributing

Contributions are welcome!

- Read setup, formatting (`black`, `ruff`), and PR guidelines in **[CONTRIBUTE.md](CONTRIBUTE.md)**.
- Report bugs or suggest features via **[GitHub Issues](https://github.com/rahulkate173/resume-builder/issues)**.

---

## 📄 License

MIT © 2024–2026 Rahul Kate
