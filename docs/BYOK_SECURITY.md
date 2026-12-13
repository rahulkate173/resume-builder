# BYOK Security, Encryption & Observability

Users can supply their own **Gemini**, **Groq**, and **SuperMemory** API keys from the **Secrets** page (`/secrets`).

## 1. Encryption & Per-Request Resolution

- Keys are encrypted at rest with **Fernet** in MongoDB (`user_secrets`) using `backend/app/core/security.py` and resolved dynamically per-request via async `ContextVar` helpers in [secrets_service.py](../backend/app/services/secrets_service.py):
  - `use_user_gemini_context(user_id)`
  - `use_user_groq_context(user_id)`
  - `use_user_supermemory_context(user_id)`
  - `use_user_github_context(user_id)`
- **Precedence**: Per-user encrypted key (when present and not blocked) -> Server `.env` fallback key -> Deterministic fallback mode.
- Raw OAuth tokens and API keys are never persisted in LangGraph state or sent into LangSmith trace spans (`redact_tokens` & payload sanitizers strip credentials and PDF binary blobs).

## 2. Model Selection & Telemetry

- Choose active Gemini and Groq model IDs from `/secrets`; updates persist via `PATCH /api/v1/secrets/{provider}`.
- Every LLM call records prompt/completion/total tokens, latency (ms), agent name, model ID, and quota/block events into `gemini_usage_events` / observability metrics visualized on `/secrets`.
- If a Gemini key triggers a quota or block error, it is automatically marked blocked until reactivated (`POST /api/v1/secrets/gemini/reactivate`).

See [GITHUB_OAUTH.md](GITHUB_OAUTH.md) for details on OAuth CSRF state hashes, scopes, and token revocation.
