# GitHub OAuth & Authorized Private Repository Access

Resume Builder supports secure GitHub OAuth for two separate user-initiated flows:

1. **Sign in with GitHub** (`/login` and `/register`) — Identity authentication only.
2. **Connect GitHub for Private Repositories** (`/profile` and `/jd-resume`) — Explicit opt-in authorization so users can select specific private (and public) repositories for resume context.

Connecting GitHub does **not** import, scan, or grant resume-generation access to every repository by default. Users must explicitly select which authorized repositories Resume Builder may analyze.

---

## 1. Requested Scopes & Minimum Permissions

| Flow | Default Scope(s) | Purpose | Repository Access |
|---|---|---|---|
| **Sign in with GitHub** (`GITHUB_OAUTH_LOGIN_SCOPE`) | `read:user user:email` | Verify GitHub user ID, login handle, and verified email address | **None** (no private or public repo scope requested; no repo token stored) |
| **Connect GitHub in Profile** (`GITHUB_OAUTH_REPO_SCOPE`) | `repo` | List authorized repositories and read metadata/languages/READMEs of repositories the user explicitly selects | Private and public repositories the user chooses (GitHub's minimum classic OAuth App scope for private repository read access) |

> **Fine-grained GitHub Apps:** If you deploy with a GitHub App configured with `Metadata: Read-only` and `Contents: Read-only` permissions instead of a classic OAuth App, set `GITHUB_OAUTH_REPO_SCOPE=""` in `backend/.env`. Resume Builder handles empty scope headers returned by fine-grained GitHub App tokens.

---

## 2. OAuth State, Callback Validation & Authorization Boundaries

- **CSRF & Replay Protection:** Starting OAuth (`POST /api/v1/auth/github/start` or `POST /api/v1/github/oauth/start`) generates a 256-bit cryptographically random `state` token (`secrets.token_urlsafe(32)`). Only its SHA-256 hash (`state_hash`) is persisted in MongoDB (`github_oauth_states`) with a 10-minute TTL (`expires_at`) and `consumed: false`.
- **Single-Use Atomic Consumption:** On callback, the backend verifies `state_hash` exists, is unconsumed, is unexpired, matches the expected `intent` (`login` vs `connect_repos`), and atomically sets `consumed: true`. Replayed or expired states are rejected with HTTP `400`.
- **Open Redirect Prevention:** `redirect_uri` must match `GITHUB_OAUTH_REDIRECT_URI` (when configured) or have path `/auth/github/callback` on an origin listed in `ALLOWED_ORIGINS`. Post-callback `next_path` values are validated against internal app route prefixes.
- **User Binding:** For `connect_repos`, the `state` record is bound to the authenticated user's `user_id` (`current_user["sub"]`). If a different authenticated user attempts to redeem that callback `state`, the backend rejects the request with HTTP `403` and invalidates the state.
- **Cross-User Isolation:** All status, repository listing, selection, context preview, and disconnect endpoints read and write strictly for `current_user["sub"]`. No user can inspect another user's token, masked token, or private repositories.

---

## 3. Token Handling & Secret Protection

- **Encryption at Rest:** User GitHub OAuth access tokens are encrypted with `app.core.secret_crypto.encrypt_secret` (authenticated stream encryption + HMAC-SHA256 keyed from `JWT_SECRET_KEY`) and stored in `user_secrets.github_oauth_encrypted_token`.
- **No Credential Exposure:**
  - Client responses only include `masked_token` (e.g., `gho_••••1234`), `token_fingerprint`, `github_login`, `granted_scopes`, and `status`.
  - `GITHUB_CLIENT_SECRET`, raw OAuth codes, and raw access tokens are never returned to the frontend or written to application logs.
  - Ephemeral repository context extracted from READMEs/descriptions is passed through `sanitize_repo_context_text()`, which redacts credential-like patterns (`ghp_`, `gho_`, `github_pat_`, `AIza`, `gsk_`, `sk-`, `AKIA`, PEM private keys, and `Bearer`/`token=` assignments) before reaching LLM prompts or generated resumes.

---

## 4. Retention Policy

- **Persisted:**
  - Encrypted OAuth token (`user_secrets.github_oauth_encrypted_token`) while connected.
  - Masked preview, token fingerprint, GitHub user ID/login, granted scopes, and status.
  - The user's explicit repository selection allowlist (`user_secrets.github_oauth_selected_repos`: `full_name`, `name`, `private`, `url`, and short metadata).
- **Not Retained Raw:**
  - Private repository source code, file trees, and raw README contents are **not** stored in `user_secrets`, `profiles`, or `resumes`.
  - During `POST /api/v1/github/oauth/repos/context`, `POST /api/v1/jd-resume/prepare`, and `POST /api/v1/jd-resume/generate`, private repository `README.md` excerpts and language metadata are fetched ephemerally in memory and discarded after generating the resume.
  - `resumes.github_repos_used` strips private `description` / `context_summary` text before saving the resume document.

---

## 5. Failure States & Public-Repository Fallback

| Condition | Backend Signal | Behavior & User Guidance |
|---|---|---|
| **Revoked or Expired Token** (GitHub HTTP `401`) | `401` (`code: "github_token_revoked"`) | Marks connection `revoked`, clears stored encrypted token, prompts user to reconnect in Profile. **Public repository fetching via username continues working.** |
| **Missing Permissions / Scope** (e.g. `read:user` or `public_repo` without `repo`) | `403` (`code: "github_missing_permissions"`) or `missing_permissions: true` | Marks connection `insufficient_scope`, explains that `repo` scope is required for private repos, and offers **Reconnect GitHub**. |
| **GitHub API Rate Limit** (`429` or `403` with `X-RateLimit-Remaining: 0`) | `429` (`code: "github_rate_limited"`) | Surfaces the reset timestamp without falsely marking the token as revoked. |
| **Inaccessible Selected Repository** (`403` SSO/org block or `404` deleted/lost access) | `403` / `404` (`code: "github_repo_inaccessible"`) | Reports the specific inaccessible repository clearly without crashing public repo workflows. |
| **OAuth Not Configured on Server** | `503` (`code: "oauth_not_configured"`) | Disables/explains OAuth setup while keeping public-repository fetching fully functional. |

---

## 6. Disconnect & Revocation Behavior

Calling **Disconnect** (`DELETE /api/v1/github/oauth/connection`) in Profile:

1. Attempts best-effort remote token revocation via GitHub's `DELETE https://api.github.com/applications/{client_id}/token` endpoint when server client credentials are configured.
2. Immediately wipes `github_oauth_encrypted_token`, `github_oauth_masked_token`, `github_oauth_token_fingerprint`, `github_oauth_scopes`, `github_oauth_selected_repos`, and metadata from `user_secrets`, setting status back to `not_configured`.
3. Preserves the user's Resume Builder account sign-in capability (users who signed in with GitHub can continue logging in with GitHub).
4. Displays direct guidance and a link to **GitHub Settings → Applications → Authorized OAuth Apps** (`https://github.com/settings/applications`) so the user can also revoke the OAuth grant directly on GitHub.
