import axios from 'axios'
import { useAuthStore } from '@/store/useAuthStore'

const configuredApiBaseUrl = (
  import.meta.env.VITE_API_BASE_URL || '/api/v1'
).replace(/\/+$/, '')

// The backend mounts every API route under /api/v1. Add that prefix when the
// deployment environment variable contains only the Render service origin.
export const API_BASE_URL = /\/api\/v1$/i.test(configuredApiBaseUrl)
  ? configuredApiBaseUrl
  : `${configuredApiBaseUrl}/api/v1`

const API_ORIGIN = API_BASE_URL.replace(/\/api\/v1$/i, '')

export function resolveBackendUrl(path: string): string {
  const trimmed = path.trim()
  if (/^(?:https?:|data:|blob:)/i.test(trimmed)) return trimmed
  if (trimmed.startsWith('/api/')) return `${API_ORIGIN}${trimmed}`
  if (trimmed.startsWith('/')) return `${API_BASE_URL}${trimmed}`
  return `${API_BASE_URL}/${trimmed}`
}

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 180_000,
  headers: { 'Content-Type': 'application/json' },
})

const SSE_STREAM_TIMEOUT_MS = 180_000

async function _fetchSseWithTimeout(
  url: string,
  init: RequestInit,
  externalSignal?: AbortSignal,
): Promise<Response> {
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, SSE_STREAM_TIMEOUT_MS)

  const onExternalAbort = () => controller.abort()
  if (externalSignal) {
    if (externalSignal.aborted) {
      clearTimeout(timer)
      controller.abort()
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true })
    }
  }

  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } catch (err) {
    if (timedOut) {
      throw new Error('Resume generation timed out after 180s. Please retry or try a different format.')
    }
    throw err
  } finally {
    clearTimeout(timer)
    externalSignal?.removeEventListener('abort', onExternalAbort)
  }
}

// Inject Bearer token automatically
api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// Auto-refresh on 401
api.interceptors.response.use(
  (res) => res,
  async (err) => {
    const original = err.config
    if (err.response?.status === 401 && !original._retry) {
      original._retry = true
      const refreshToken = useAuthStore.getState().refreshToken
      if (refreshToken) {
        try {
          const { data } = await api.post('/auth/refresh', { refresh_token: refreshToken })
          useAuthStore.getState().setTokens(data.access_token, data.refresh_token)
          original.headers.Authorization = `Bearer ${data.access_token}`
          return api(original)
        } catch {
          useAuthStore.getState().logout()
          window.location.href = '/login'
        }
      }
    }
    return Promise.reject(err)
  }
)

// ── Auth ──────────────────────────────────────────────────────────────────────
export interface GitHubOAuthConfig {
  enabled: boolean
  login_scopes: string[]
  repo_scopes: string[]
  login_explanation: string
  repo_explanation: string
}

export interface GitHubOAuthStartResponse {
  authorize_url: string
  state: string
  intent: 'login' | 'connect_repos'
  requested_scopes: string[]
  scope_explanation: string
}

export interface GitHubOAuthCallbackPayload {
  code?: string
  state: string
  error?: string
  error_description?: string
}

export interface GoogleOAuthConfig {
  enabled: boolean
  login_scopes: string[]
  login_explanation: string
}

export interface GoogleOAuthStartResponse {
  authorize_url: string
  state: string
  requested_scopes: string[]
  scope_explanation: string
}

export interface GoogleOAuthCallbackPayload {
  code?: string
  state: string
  error?: string
  error_description?: string
}

export interface GoogleLoginTokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  is_new_user: boolean
  google_email: string
  name: string
  next_path: string
}

export interface SelectedGitHubRepo {
  full_name: string
  name: string
  private: boolean
  url: string
  description?: string
  language?: string
  topics?: string[]
  stars?: number
}

export interface GitHubOAuthStatus {
  oauth_configured: boolean
  connected: boolean
  status: 'not_configured' | 'active' | 'revoked' | 'insufficient_scope'
  status_reason: string | null
  github_login: string
  avatar_url: string
  masked_token: string
  token_fingerprint: string
  granted_scopes: string[]
  has_private_repo_access: boolean
  selected_repos: SelectedGitHubRepo[]
  connected_at: string | null
  updated_at: string | null
  revocation_url: string
  retention_policy: string
}

export interface GitHubAuthorizedRepo {
  id: number
  name: string
  full_name: string
  description: string
  url: string
  language: string
  topics: string[]
  stars: number
  fork: boolean
  private: boolean
  updated_at?: string | null
  default_branch?: string
  selected: boolean
}

export interface GitHubAuthorizedReposResponse {
  repositories: GitHubAuthorizedRepo[]
  github_login: string
  granted_scopes: string[]
  has_private_repo_access: boolean
  missing_permissions: boolean
  warning: string
}

export interface GitHubRepoContextResponse {
  full_name: string
  name: string
  private: boolean
  url: string
  description: string
  language: string
  languages: string[]
  topics: string[]
  stars: number
  context_summary: string
  retained_in_db: boolean
}

export function extractApiErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const msg = (detail as { message?: unknown }).message
    if (typeof msg === 'string' && msg.trim()) return msg
  }
  if (err instanceof Error && err.message.trim()) return err.message
  return fallback
}

export const authApi = {
  register: (username: string, email: string, password: string) =>
    api.post('/auth/register', { username, email, password }),
  login: (username: string, password: string) =>
    api.post('/auth/login', { username, password }),
  me: () => api.get('/auth/me'),
  githubConfig: () => api.get<GitHubOAuthConfig>('/auth/github/config'),
  githubStart: (redirectUri?: string, nextPath?: string) =>
    api.post<GitHubOAuthStartResponse>('/auth/github/start', {
      redirect_uri: redirectUri,
      next_path: nextPath,
    }),
  githubCallback: (payload: GitHubOAuthCallbackPayload) =>
    api.post('/auth/github/callback', payload),
  googleConfig: () => api.get<GoogleOAuthConfig>('/auth/google/config'),
  googleStart: (redirectUri?: string, nextPath?: string) =>
    api.post<GoogleOAuthStartResponse>('/auth/google/start', {
      redirect_uri: redirectUri,
      next_path: nextPath,
    }),
  googleCallback: (payload: GoogleOAuthCallbackPayload) =>
    api.post<GoogleLoginTokenResponse>('/auth/google/callback', payload),
}

// ── GitHub OAuth (Private Repository Authorization) ───────────────────────────
export const githubOAuthApi = {
  status: () => api.get<GitHubOAuthStatus>('/github/oauth/status'),
  start: (redirectUri?: string, nextPath?: string) =>
    api.post<GitHubOAuthStartResponse>('/github/oauth/start', {
      redirect_uri: redirectUri,
      next_path: nextPath,
    }),
  callback: (payload: GitHubOAuthCallbackPayload) =>
    api.post<GitHubOAuthStatus>('/github/oauth/callback', payload),
  repos: (visibility: 'all' | 'public' | 'private' = 'all') =>
    api.get<GitHubAuthorizedReposResponse>(`/github/oauth/repos?visibility=${visibility}`),
  selectRepos: (repositories: SelectedGitHubRepo[]) =>
    api.put<GitHubOAuthStatus>('/github/oauth/selected-repos', { repositories }),
  previewContext: (fullName: string) =>
    api.post<GitHubRepoContextResponse>('/github/oauth/repos/context', { full_name: fullName }),
  disconnect: () =>
    api.delete<{
      disconnected: boolean
      github_revoked_remotely: boolean
      message: string
      revocation_url: string
    }>('/github/oauth/connection'),
}

// ── Profile ───────────────────────────────────────────────────────────────────
export interface LinkedInSyncStatus {
  configured: boolean
  connected: boolean
  linkedin: string
  linkedin_username: string
  synced_at: string | null
  import_counts: Record<string, number>
}

export interface LinkedInScrapeResponse {
  status: string
  cached: boolean
  applied: boolean
  linkedin_url: string
  linkedin_username: string
  synced_at: string
  counts: Record<string, number>
  imported: Record<string, unknown>
  profile: Record<string, unknown> | null
}

export const profileApi = {
  get: () => api.get('/profiles/me'),
  update: (data: Record<string, unknown>) => api.put('/profiles/me', data),
  githubRepos: (githubUsername: string) =>
    api.post('/profiles/github/repos', { github_username: githubUsername }),
  linkedinStatus: () => api.get<LinkedInSyncStatus>('/profiles/linkedin/status'),
  linkedinScrape: (payload: {
    linkedin_url: string
    apply?: boolean
    merge?: boolean
    force_refresh?: boolean
  }) => api.post<LinkedInScrapeResponse>('/profiles/linkedin/scrape', payload, { timeout: 210_000 }),
  linkedinDisconnect: () => api.delete('/profiles/linkedin/connection'),
  parseResume: (file: File, apply = false, useGroq = false) => {
    const form = new FormData()
    form.append('file', file)
    const params = new URLSearchParams()
    if (apply) params.set('apply', 'true')
    if (useGroq) params.set('use_groq', 'true')
    const query = params.toString()
    return api.post(`/profiles/parse-resume${query ? `?${query}` : ''}`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60_000,
    })
  },
}

// ── Resumes ───────────────────────────────────────────────────────────────────
export const resumeApi = {
  list: (limit = 20, skip = 0) => api.get(`/resumes?limit=${limit}&skip=${skip}`),
  get: (id: string) => api.get(`/resumes/${id}`),
  create: (data: Record<string, unknown>) => api.post('/resumes', data),
  update: (id: string, data: Record<string, unknown>) => api.put(`/resumes/${id}`, data),
  delete: (id: string) => api.delete(`/resumes/${id}`),
  duplicate: (id: string) => api.post(`/resumes/${id}/duplicate`),
  exportPdf: (id: string) =>
    api.post(`/resumes/${id}/export/pdf`, {}, { responseType: 'blob' }),
}

// ── Agents ────────────────────────────────────────────────────────────────────
export const agentApi = {
  rewriteBullet: (bullet: string, jobRole: string, jobDescription: string) =>
    api.post('/agents/rewrite-bullet', { bullet, job_role: jobRole, job_description: jobDescription }),
  atsAudit: (resumeId?: string, latexSource?: string, jobDescription?: string) =>
    api.post('/agents/ats-audit', { resume_id: resumeId, latex_source: latexSource, job_description: jobDescription }),
  tailorToJd: (resumeId: string, jobDescription: string, jobRole: string, company: string) =>
    api.post('/agents/tailor-to-jd', { resume_id: resumeId, job_description: jobDescription, job_role: jobRole, company }),
  generateSummary: (jobRole: string, jobDescription: string, seniority: string, profileSnapshot?: Record<string, unknown>) =>
    api.post('/agents/generate-summary', { job_role: jobRole, job_description: jobDescription, seniority, profile_snapshot: profileSnapshot }),
  modelStatus: () => api.get('/agents/models'),
}

// ── Health ────────────────────────────────────────────────────────────────────
export const healthApi = {
  check: () => api.get('/health'),
}

// ── Secrets & Observability ───────────────────────────────────────────────────
export interface GeminiSecretStatus {
  has_key: boolean
  masked_key: string
  key_fingerprint: string
  label: string
  status: 'not_configured' | 'active' | 'blocked'
  blocked_at: string | null
  block_reason: string | null
  block_count: number
  free_tier_token_limit: number
  tokens_consumed_current_key: number
  requests_current_key: number
  model: string
  server_fallback_available: boolean
  updated_at: string | null
}

export interface GroqSecretStatus {
  has_key: boolean
  masked_key: string
  key_fingerprint: string
  label: string
  status: 'not_configured' | 'active' | 'blocked'
  blocked_at: string | null
  block_reason: string | null
  block_count: number
  model: string
  server_fallback_available: boolean
  updated_at: string | null
}

export interface ObservabilityTimelinePoint {
  timestamp: string
  label: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cumulative_tokens: number
  status: 'success' | 'blocked' | 'error'
  agent: string
  key_fingerprint: string
  masked_key: string
  block_reason: string | null
  latency_ms: number
}

export interface ObservabilityAgentBreakdown {
  agent: string
  total_tokens: number
  prompt_tokens: number
  completion_tokens: number
  requests: number
  blocked_count: number
}

export interface ObservabilityKeyHistoryItem {
  key_fingerprint: string
  masked_key: string
  label: string
  status: 'active' | 'blocked' | 'replaced' | 'server_env'
  tokens_consumed: number
  prompt_tokens: number
  completion_tokens: number
  requests: number
  blocked_count: number
  blocked_at: string | null
  block_reason: string | null
  last_used_at: string | null
}

export interface ObservabilityData {
  summary: {
    total_tokens: number
    prompt_tokens: number
    completion_tokens: number
    current_key_tokens: number
    current_key_requests: number
    total_requests: number
    successful_requests: number
    blocked_events_count: number
    key_status: 'not_configured' | 'active' | 'blocked'
    blocked_at: string | null
    block_reason: string | null
    free_tier_token_limit: number
    quota_used_percent: number
    key_fingerprint: string
    masked_key: string
    label: string
  }
  timeline: ObservabilityTimelinePoint[]
  by_agent: ObservabilityAgentBreakdown[]
  key_history: ObservabilityKeyHistoryItem[]
}

export const secretsApi = {
  getGemini: () => api.get<GeminiSecretStatus>('/secrets/gemini'),
  saveGemini: (payload: {
    api_key: string
    label?: string
    model?: string
    free_tier_token_limit?: number
  }) => api.put<GeminiSecretStatus>('/secrets/gemini', payload),
  updateGemini: (payload: {
    api_key?: string
    label?: string
    model?: string
    free_tier_token_limit?: number
  }) => api.patch<GeminiSecretStatus>('/secrets/gemini', payload),
  reactivateGemini: () => api.post<GeminiSecretStatus>('/secrets/gemini/reactivate'),
  deleteGemini: () => api.delete('/secrets/gemini'),

  // ── Groq ────────────────────────────────────────────────────────────────
  getGroq: () => api.get<GroqSecretStatus>('/secrets/groq'),
  saveGroq: (payload: {
    api_key: string
    label?: string
    model?: string
  }) => api.put<GroqSecretStatus>('/secrets/groq', payload),
  updateGroq: (payload: {
    api_key?: string
    label?: string
    model?: string
  }) => api.patch<GroqSecretStatus>('/secrets/groq', payload),
  deleteGroq: () => api.delete('/secrets/groq'),

  getObservability: (scope: 'all' | 'current' = 'all', limit = 100) =>
    api.get<ObservabilityData>(`/secrets/observability?scope=${scope}&limit=${limit}`),
}

// ── JD Resume (Agentic pipeline) ──────────────────────────────────────────────
export interface JDGitHubRepoCandidate {
  name: string
  full_name?: string
  description: string
  context_summary?: string
  language: string
  languages?: string[]
  topics: string[]
  stars: number
  url: string
  private?: boolean
  authorized?: boolean
  relevance_score?: number
}

export interface JDProfileProjectCandidate {
  name: string
  tech_stack?: string
  duration?: string
  bullets?: string[]
  link?: string
}

export interface JDProfileExperienceCandidate {
  company: string
  role: string
  duration?: string
  location?: string
  bullets?: string[]
}

export interface JDPrepareResponse {
  company: string
  company_url?: string
  job_role: string
  company_info: string
  tavily_used: boolean
  summary: string
  github_username: string
  github_fetch_status: string
  github_fetch_error: string
  github_repos: JDGitHubRepoCandidate[]
  github_oauth_connected?: boolean
  github_oauth_status?: string
  github_oauth_login?: string
  github_oauth_warning?: string
  github_selected_repos_count?: number
  profile_projects: JDProfileProjectCandidate[]
  profile_experience?: JDProfileExperienceCandidate[]
  profile_skills?: string[]
  profile_languages?: string[]
  default_max_projects: number
}

export interface JDHITLOptions {
  companyUrl?: string
  verifiedCompanyInfo?: string
  selectedProfileProjects?: JDProfileProjectCandidate[]
  selectedGithubRepos?: JDGitHubRepoCandidate[]
  selectedExperience?: JDProfileExperienceCandidate[]
  selectedSkills?: string[]
  selectedLanguages?: string[]
  maxProjects?: number
  humanFeedback?: string
  userPrompt?: string
  enableHitl?: boolean
  hitlApproved?: boolean
}

export interface JDHitlResumePayload {
  thread_id: string
  approved?: boolean
  abort?: boolean
  human_feedback?: string
  user_prompt?: string
  template_key?: string
  verified_company_info?: string
  selected_profile_projects?: JDProfileProjectCandidate[]
  selected_github_repos?: JDGitHubRepoCandidate[]
  selected_experience?: JDProfileExperienceCandidate[]
  selected_skills?: string[]
  selected_languages?: string[]
  max_projects?: number
}

export const jdResumeApi = {
  prepare: (jobRole: string, company: string, jobDescription: string, companyUrl?: string) =>
    api.post<JDPrepareResponse>('/jd-resume/prepare', {
      job_role: jobRole,
      company,
      ...(companyUrl?.trim() ? { company_url: companyUrl.trim() } : {}),
      job_description: jobDescription,
    }),

  searchCompany: (jobRole: string, company: string, jobDescription: string, companyUrl?: string) =>
    api.post<{ company: string; company_url?: string; company_info: string; tavily_used: boolean }>(
      '/jd-resume/company-search',
      {
        job_role: jobRole,
        company,
        ...(companyUrl?.trim() ? { company_url: companyUrl.trim() } : {}),
        job_description: jobDescription,
      }
    ),

  /**
   * Generate resume with JD using 7-agent pipeline.
   * Returns an EventSource-compatible URL for SSE progress.
   * The caller should use fetch() with the auth token for SSE.
   */
  generate: (jobRole: string, company: string, jobDescription: string, templateKey = 'executive') =>
    api.post('/jd-resume/generate', {
      job_role: jobRole,
      company,
      job_description: jobDescription,
      template_key: templateKey,
    }, {
      // Stream the response
      responseType: 'stream',
      timeout: 180_000, // 3 min for full pipeline
    }),

  /**
   * Low-level fetch with SSE streaming — preferred for progress UI.
   * Returns an AbortController for cancellation + AsyncIterable of step objects.
   */
  streamGenerate: async (
    jobRole: string,
    company: string,
    jobDescription: string,
    onStep: (step: Record<string, unknown>) => void,
    signal?: AbortSignal,
    templateKey = 'executive',
    hitlOptions?: JDHITLOptions,
  ): Promise<Record<string, unknown>> => {
    const token = useAuthStore.getState().token
    const payload: Record<string, unknown> = {
      job_role: jobRole,
      company,
      job_description: jobDescription,
      template_key: templateKey,
    }
    if (hitlOptions) {
      if (hitlOptions.companyUrl !== undefined && hitlOptions.companyUrl.trim()) {
        payload.company_url = hitlOptions.companyUrl.trim()
      }
      if (hitlOptions.verifiedCompanyInfo !== undefined) {
        payload.verified_company_info = hitlOptions.verifiedCompanyInfo
      }
      if (hitlOptions.selectedProfileProjects !== undefined) {
        payload.selected_profile_projects = hitlOptions.selectedProfileProjects
      }
      if (hitlOptions.selectedGithubRepos !== undefined) {
        payload.selected_github_repos = hitlOptions.selectedGithubRepos
      }
      if (hitlOptions.selectedExperience !== undefined) {
        payload.selected_experience = hitlOptions.selectedExperience
      }
      if (hitlOptions.selectedSkills !== undefined) {
        payload.selected_skills = hitlOptions.selectedSkills
      }
      if (hitlOptions.selectedLanguages !== undefined) {
        payload.selected_languages = hitlOptions.selectedLanguages
      }
      if (hitlOptions.maxProjects !== undefined) {
        payload.max_projects = hitlOptions.maxProjects
      }
      if (hitlOptions.humanFeedback !== undefined) {
        payload.human_feedback = hitlOptions.humanFeedback
      }
      if (hitlOptions.userPrompt !== undefined) {
        payload.user_prompt = hitlOptions.userPrompt
      }
      if (hitlOptions.enableHitl !== undefined) {
        payload.enable_hitl = hitlOptions.enableHitl
      }
      if (hitlOptions.hitlApproved !== undefined) {
        payload.hitl_approved = hitlOptions.hitlApproved
      }
    }
    const resp = await _fetchSseWithTimeout(
      `${API_BASE_URL}/jd-resume/generate`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
      },
      signal,
    )

    return await _readSseStream(resp, onStep)
  },

  resumeHitl: async (
    payload: JDHitlResumePayload,
    onStep: (step: Record<string, unknown>) => void,
    signal?: AbortSignal,
  ): Promise<Record<string, unknown>> => {
    const token = useAuthStore.getState().token
    const resp = await _fetchSseWithTimeout(
      `${API_BASE_URL}/jd-resume/hitl/resume`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(payload),
      },
      signal,
    )

    return await _readSseStream(resp, onStep)
  },
}

async function _readSseStream(
  resp: Response,
  onStep: (step: Record<string, unknown>) => void,
): Promise<Record<string, unknown>> {
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }))
    throw new Error(err.detail || 'JD pipeline failed')
  }

  const reader = resp.body?.getReader()
  const decoder = new TextDecoder()
  let finalResult: Record<string, unknown> = {}

  if (!reader) throw new Error('No response body')

  try {
    let buf = ''
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const step = JSON.parse(line.slice(6))
            if (step.type === 'done' || step.type === 'error' || step.type === 'hitl_required') {
              finalResult = step
            }
            onStep(step)
          } catch { /* ignore parse errors */ }
        }
      }
    }
  } finally {
    reader.releaseLock()
  }

  return finalResult
}

// ── AI Resume Copilot Chatbot ─────────────────────────────────────────────────
export interface CopilotPatchPreview {
  id: string
  section:
    | 'professional_summary'
    | 'experience'
    | 'projects'
    | 'skills'
    | 'education'
    | 'achievements'
    | 'certifications'
  title: string
  summary: string
  before: string
  after: string
  patch_data: Record<string, unknown>
  status: 'pending' | 'applied' | 'dismissed'
}

export interface CopilotMessageItem {
  id: string
  role: 'user' | 'assistant'
  content: string
  created_at: string
  model_used?: string
  fallback_used?: boolean
  blocked?: boolean
  patches?: CopilotPatchPreview[]
}

export interface CopilotThreadSummary {
  thread_id: string
  title: string
  resume_id?: string | null
  message_count: number
  last_message: string
  created_at: string
  updated_at: string
}

export interface CopilotThreadDetail {
  thread_id: string
  title: string
  resume_id?: string | null
  messages: CopilotMessageItem[]
  created_at: string
  updated_at: string
}

export interface CopilotChatResponse {
  thread_id: string
  message_id: string
  reply: string
  patches: CopilotPatchPreview[]
  model_used: string
  fallback_used: boolean
  blocked: boolean
  created_at: string
}

export const copilotApi = {
  listThreads: (resumeId?: string | null) =>
    api.get<CopilotThreadSummary[]>(
      resumeId ? `/copilot/threads?resume_id=${encodeURIComponent(resumeId)}` : '/copilot/threads'
    ),
  createThread: (resumeId?: string | null, title?: string) =>
    api.post<CopilotThreadSummary>('/copilot/threads', {
      resume_id: resumeId || undefined,
      title: title || undefined,
    }),
  getThread: (threadId: string) =>
    api.get<CopilotThreadDetail>(`/copilot/threads/${encodeURIComponent(threadId)}`),
  deleteThread: (threadId: string) =>
    api.delete(`/copilot/threads/${encodeURIComponent(threadId)}`),
  chat: (payload: {
    message: string
    thread_id?: string | null
    resume_id?: string | null
    job_description?: string
    resume_snapshot?: Record<string, unknown>
  }) => api.post<CopilotChatResponse>('/copilot/chat', payload),
  chatStream: async (
    payload: {
      message: string
      thread_id?: string | null
      resume_id?: string | null
      job_description?: string
      resume_snapshot?: Record<string, unknown>
    },
    onEvent: (event: Record<string, unknown>) => void,
    signal?: AbortSignal,
  ): Promise<CopilotChatResponse> => {
    const token = useAuthStore.getState().token
    const resp = await fetch(`${API_BASE_URL}/copilot/chat/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
      signal,
    })
    const result = await _readSseStream(resp, onEvent)
    if (result.type === 'error') {
      throw new Error(String(result.message || 'Copilot streaming failed.'))
    }
    return result as unknown as CopilotChatResponse
  },
  updatePatchStatus: (threadId: string, patchId: string, status: 'applied' | 'dismissed') =>
    api.patch(`/copilot/threads/${encodeURIComponent(threadId)}/patches/${encodeURIComponent(patchId)}`, {
      status,
    }),
}

export interface TemplateCatalogItem {
  id?: string
  key: string
  label: string
  name: string
  category?: string
  tag: string
  description: string
  source: 'built_in' | 'overleaf' | 'custom'
  source_type?: 'screenshot' | 'pdf' | 'text' | 'latex'
  page: number
  overleaf_id?: string
  slug?: string
  author?: string
  license?: string
  last_updated?: string
  top_pick?: boolean
  tags?: string[]
  documentclass?: string
  overleaf_url?: string
  source_url?: string
  pdf_url?: string
  thumbnail_url?: string
  preview_image?: string
  has_latex?: boolean
  has_pdf?: boolean
  compiled_ok?: boolean
  compile_error?: string
  model_used?: string
  source_notes?: string
  created_at?: string
  updated_at?: string
}

export interface TemplateDetailResponse extends TemplateCatalogItem {
  latex_source: string
  sample_latex?: string
}

export const templatesApi = {
  list: (params?: { q?: string; page?: number; source?: 'built_in' | 'overleaf' | 'custom' }) =>
    api.get<{
      built_in: TemplateCatalogItem[]
      overleaf: TemplateCatalogItem[]
      custom?: TemplateCatalogItem[]
      total: number
    }>('/templates', { params }),

  get: (key: string) => api.get<TemplateDetailResponse>(`/templates/${encodeURIComponent(key)}`),

  listCustom: () =>
    api.get<{ templates: TemplateCatalogItem[]; total: number }>('/templates/custom'),

  generateCustom: (payload: {
    file?: File | null
    pastedText?: string
    name?: string
    styleNotes?: string
    compilePreview?: boolean
  }) => {
    const form = new FormData()
    if (payload.file) form.append('file', payload.file)
    if (payload.pastedText) form.append('pasted_text', payload.pastedText)
    if (payload.name) form.append('name', payload.name)
    if (payload.styleNotes) form.append('style_notes', payload.styleNotes)
    form.append('compile_preview', String(payload.compilePreview ?? true))
    return api.post<TemplateDetailResponse>('/templates/custom/generate', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180_000,
    })
  },

  getCustom: (key: string) =>
    api.get<TemplateDetailResponse>(`/templates/custom/${encodeURIComponent(key)}`),

  updateCustom: (
    key: string,
    payload: {
      name?: string
      description?: string
      tag?: string
      tags?: string[]
      latex_source?: string
      recompile_preview?: boolean
    },
  ) =>
    api.put<TemplateDetailResponse>(`/templates/custom/${encodeURIComponent(key)}`, payload, {
      timeout: 120_000,
    }),

  deleteCustom: (key: string) =>
    api.delete(`/templates/custom/${encodeURIComponent(key)}`),

  fetchCustomPdfBlobUrl: async (key: string): Promise<string> => {
    const resp = await api.get(`/templates/custom/${encodeURIComponent(key)}/preview-pdf`, {
      responseType: 'blob',
      timeout: 60_000,
    })
    const blob = new Blob([resp.data], { type: 'application/pdf' })
    return URL.createObjectURL(blob)
  },

  getFallbackThumbnailUrl: (key: string) =>
    `${API_BASE_URL}/templates/${encodeURIComponent(key)}/thumbnail`,

  getPreviewImageUrl: (template: Pick<TemplateCatalogItem, 'key' | 'overleaf_id' | 'preview_image' | 'thumbnail_url'>) => {
    const candidate = (template.thumbnail_url || template.preview_image || '').trim()
    if (candidate) return resolveBackendUrl(candidate)
    return `${API_BASE_URL}/templates/${encodeURIComponent(template.key)}/thumbnail`
  },

  getPreviewPdfUrl: (key: string) =>
    `${API_BASE_URL}/templates/${encodeURIComponent(key)}/preview-pdf`,
}

export default api
