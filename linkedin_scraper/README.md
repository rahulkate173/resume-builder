# LinkedIn Profile Scraper (FastAPI + Streamlit + Apify)

A modular single-profile LinkedIn scraper powered by **Apify** (`harvestapi/linkedin-profile-scraper`, Actor ID `LpVuK3Zozwuipa5bp`), a **FastAPI** backend, and a **Streamlit** frontend.

## Key Features

- **Single-Profile Only:** Strictly validates and normalizes one `/in/<username>` LinkedIn URL per request (rejects bulk inputs and non-profile URLs).
- **Rich Data Extraction:** Displays name, headline, location, profile/cover images, badges (`Open to Work`, `Hiring`, `Verified`, `Premium`), about summary, experience timeline, education, searchable skills with role/certification links, projects, certifications, honors & awards, courses, languages, publications, patents, volunteering, recommendations, featured items, interests, and related profiles.
- **Modular Separation:** Independent `backend/` (FastAPI + Pydantic v2 + ApifyClient) and `frontend/` (Streamlit + HTTPX client) folders.
- **Sample Preview & Caching:** Preview `EXAMPLE_dataset_linkedin-profile-scraper.json` via `/api/v1/profiles/sample` without spending Apify credits, plus an in-memory TTL cache with a `force_refresh` option.
- **Exports:** Download scraped profiles as Raw JSON, Markdown summary, or Skills CSV.

## Project Structure

```text
linkedin_scraper/
├── .env                                         # Local secrets (APIFY_TOKEN)
├── .env.example                                 # Environment variable template
├── EXAMPLE_dataset_linkedin-profile-scraper.json
├── backend/
│   ├── requirements.txt
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py                              # FastAPI app factory
│   │   ├── core/                                # Config, exceptions, logging
│   │   ├── models/                              # Pydantic request/response schemas
│   │   ├── services/                            # URL validator, Apify client, mapper
│   │   └── api/routes/                          # /health, /profiles/scrape, /profiles/sample
│   └── tests/
└── frontend/
    ├── requirements.txt
    ├── app.py                                   # Streamlit entrypoint
    ├── config.py
    ├── api_client.py
    ├── components/                              # Modular UI sections & CSS
    └── tests/
```

## Setup

1. Ensure `.env` in the project root contains your Apify token (see `.env.example`):

   ```env
   APIFY_TOKEN=your_apify_api_token_here
   ```

2. **Install & Run the FastAPI Backend** (Terminal 1):

   ```powershell
   cd backend
   uv venv .venv
   .\.venv\Scripts\python -m pip install -r requirements.txt
   .\.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```

   API docs will be available at `http://127.0.0.1:8000/docs`.

3. **Install & Run the Streamlit Frontend** (Terminal 2):

   ```powershell
   cd frontend
   uv venv .venv
   .\.venv\Scripts\python -m pip install -r requirements.txt
   .\.venv\Scripts\streamlit run app.py
   ```

   Open `http://localhost:8501` in your browser.

## Running Tests

```powershell
# Backend tests
cd backend
.\.venv\Scripts\pytest -v

# Frontend tests
cd frontend
.\.venv\Scripts\pytest -v
```
