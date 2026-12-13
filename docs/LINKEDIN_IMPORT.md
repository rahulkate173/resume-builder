# LinkedIn Profile Import (`linkedin_scraper/`)

BuildCV supports importing resume-ready sections directly from a single public LinkedIn profile URL (`/in/<username>`) using **Apify** (`harvestapi/linkedin-profile-scraper`, Actor ID `LpVuK3Zozwuipa5bp`).

---

## 1. Integrated Backend Flow

Implemented in [backend/app/services/linkedin_scraper_service.py](../backend/app/services/linkedin_scraper_service.py) and exposed via [backend/app/routers/profiles.py](../backend/app/routers/profiles.py):

- Validates and normalizes one `/in/<username>` LinkedIn URL per request (bulk inputs and non-profile URLs are rejected).
- Uses `APIFY_TOKEN` from `backend/.env` (see [backend/.env.example](../backend/.env.example)).
- Extracts resume-relevant fields: summary/about, experience, education, skills, projects, certifications, honors & awards/achievements, featured items, and languages.
- Caches scraped responses in-memory with a TTL and supports `force_refresh=true`.
- Merges imported items into the authenticated user's profile (`UserProfile`).

### Profile Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/profiles/linkedin/status` | Check whether `APIFY_TOKEN` is configured and inspect sync counts/status |
| `POST` | `/api/v1/profiles/linkedin/scrape` | Scrape `/in/<handle>`, map sections, and optionally apply/merge into profile |
| `DELETE` | `/api/v1/profiles/linkedin/connection` | Clear LinkedIn sync metadata without deleting edited resume sections |

---

## 2. Running the Standalone `linkedin_scraper/` App

The `linkedin_scraper/` directory can also run standalone with its own FastAPI API + Streamlit UI and includes [EXAMPLE_dataset_linkedin-profile-scraper.json](../linkedin_scraper/EXAMPLE_dataset_linkedin-profile-scraper.json) for sample previews without spending Apify credits:

```bash
cd linkedin_scraper
cp .env.example .env   # Set APIFY_TOKEN=your_apify_api_token_here

# Terminal 1 — FastAPI scraper API (http://127.0.0.1:8000/docs)
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 — Streamlit explorer UI (http://localhost:8501)
cd ../frontend
pip install -r requirements.txt
streamlit run app.py
```

For full standalone module tests and export options (Raw JSON, Markdown summary, Skills CSV), see [linkedin_scraper/README.md](../linkedin_scraper/README.md).
