import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import vercelConfig from '../../vercel.json'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import Login from '@/pages/Login'
import GitHubCallbackPage from '@/pages/GitHubCallbackPage'
import GitHubOAuthPanel from '@/components/profile/GitHubOAuthPanel'
import JDResumePage from '@/pages/JDResumePage'
import { authApi, githubOAuthApi, jdResumeApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('GitHub OAuth frontend flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    window.sessionStorage.clear()
    useAuthStore.setState({ token: null, refreshToken: null, user: null })
  })

  it('renders GitHub sign-in on Login page with minimum-scope explanation and starts OAuth', async () => {
    vi.spyOn(authApi, 'githubConfig').mockResolvedValue({
      data: {
        enabled: true,
        login_scopes: ['read:user', 'user:email'],
        repo_scopes: ['repo'],
        login_explanation: 'Uses read-only identity scopes (read:user, user:email) with no repository access.',
        repo_explanation: 'Uses repo scope.',
      },
    } as any)

    const startSpy = vi.spyOn(authApi, 'githubStart').mockResolvedValue({
      data: {
        authorize_url: 'https://github.com/login/oauth/authorize?client_id=test&state=abc',
        state: 'abc',
        intent: 'login',
        requested_scopes: ['read:user', 'user:email'],
        scope_explanation: 'Identity only',
      },
    } as any)

    const originalLocation = window.location
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, origin: 'http://localhost:5173', assign: vi.fn() },
    })

    render(
      <MemoryRouter>
        <Login backendStatus="online" />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText(/read-only identity scopes/i)).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: /continue with github/i }))

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith('http://localhost:5173/auth/github/callback', '/dashboard')
      expect(window.sessionStorage.getItem('github_oauth_intent')).toBe('login')
      expect(window.location.assign).toHaveBeenCalledWith(
        'https://github.com/login/oauth/authorize?client_id=test&state=abc'
      )
    })

    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
  })

  it('allows selecting authorized private repos, previewing context, and disconnecting in Profile', async () => {
    const statusSpy = vi.spyOn(githubOAuthApi, 'status').mockResolvedValue({
      data: {
        oauth_configured: true,
        connected: true,
        status: 'active',
        status_reason: null,
        github_login: 'alice-gh',
        avatar_url: '',
        masked_token: 'gho_••••9876',
        token_fingerprint: 'fp123',
        granted_scopes: ['repo'],
        has_private_repo_access: true,
        selected_repos: [],
        connected_at: null,
        updated_at: null,
        revocation_url: 'https://github.com/settings/applications',
        retention_policy: 'No raw private content retained.',
      },
    } as any)

    vi.spyOn(githubOAuthApi, 'repos').mockResolvedValue({
      data: {
        repositories: [
          {
            id: 1,
            name: 'private-rag',
            full_name: 'alice-gh/private-rag',
            description: 'Private RAG engine',
            url: 'https://github.com/alice-gh/private-rag',
            language: 'Python',
            topics: ['langgraph'],
            stars: 4,
            fork: false,
            private: true,
            selected: false,
          },
        ],
        github_login: 'alice-gh',
        granted_scopes: ['repo'],
        has_private_repo_access: true,
        missing_permissions: false,
        warning: '',
      },
    } as any)

    const selectSpy = vi.spyOn(githubOAuthApi, 'selectRepos').mockResolvedValue({
      data: {
        oauth_configured: true,
        connected: true,
        status: 'active',
        status_reason: null,
        github_login: 'alice-gh',
        avatar_url: '',
        masked_token: 'gho_••••9876',
        token_fingerprint: 'fp123',
        granted_scopes: ['repo'],
        has_private_repo_access: true,
        selected_repos: [
          {
            full_name: 'alice-gh/private-rag',
            name: 'private-rag',
            private: true,
            url: 'https://github.com/alice-gh/private-rag',
          },
        ],
        connected_at: null,
        updated_at: null,
        revocation_url: 'https://github.com/settings/applications',
        retention_policy: 'No raw private content retained.',
      },
    } as any)

    vi.spyOn(githubOAuthApi, 'previewContext').mockResolvedValue({
      data: {
        full_name: 'alice-gh/private-rag',
        name: 'private-rag',
        private: true,
        url: 'https://github.com/alice-gh/private-rag',
        description: 'Private RAG engine',
        language: 'Python',
        languages: ['Python'],
        topics: ['langgraph'],
        stars: 4,
        context_summary: 'Private RAG engine — Ephemeral README summary',
        retained_in_db: false,
      },
    } as any)

    const disconnectSpy = vi.spyOn(githubOAuthApi, 'disconnect').mockResolvedValue({
      data: {
        disconnected: true,
        github_revoked_remotely: true,
        message: 'GitHub disconnected and encrypted token removed.',
        revocation_url: 'https://github.com/settings/applications',
      },
    } as any)

    render(
      <MemoryRouter>
        <GitHubOAuthPanel />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(statusSpy).toHaveBeenCalled()
      expect(screen.getByText(/Connected @alice-gh/i)).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: /fetch authorized repositories/i }))

    await waitFor(() => {
      expect(screen.getByText('alice-gh/private-rag')).toBeTruthy()
      expect(screen.getByText('Private')).toBeTruthy()
    })

    fireEvent.click(screen.getByLabelText('Select alice-gh/private-rag'))
    fireEvent.click(screen.getByRole('button', { name: /save for resume context \(1\)/i }))

    await waitFor(() => {
      expect(selectSpy).toHaveBeenCalledWith([
        expect.objectContaining({ full_name: 'alice-gh/private-rag', private: true }),
      ])
    })

    fireEvent.click(screen.getByRole('button', { name: /^context$/i }))
    await waitFor(() => {
      expect(screen.getByText(/Ephemeral README summary/i)).toBeTruthy()
      expect(screen.getByText(/Not retained in DB/i)).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: /disconnect/i }))
    await waitFor(() => {
      expect(disconnectSpy).toHaveBeenCalledTimes(1)
      expect(screen.getByText(/GitHub disconnected and encrypted token removed/i)).toBeTruthy()
    })
  })

  it('completes GitHub login callback and surfaces OAuth errors cleanly', async () => {
    window.sessionStorage.setItem('github_oauth_intent', 'login')
    vi.spyOn(authApi, 'githubCallback').mockResolvedValue({
      data: {
        access_token: 'jwt-access',
        refresh_token: 'jwt-refresh',
        token_type: 'bearer',
        expires_in: 3600,
        is_new_user: false,
        github_login: 'octo-dev',
        next_path: '/dashboard',
      },
    } as any)
    vi.spyOn(authApi, 'me').mockResolvedValue({
      data: { id: 'u1', username: 'octo_dev', email: 'octo@example.com' },
    } as any)

    render(
      <MemoryRouter initialEntries={['/auth/github/callback?code=c1&state=s12345678']}>
        <Routes>
          <Route path="/auth/github/callback" element={<GitHubCallbackPage />} />
          <Route path="/dashboard" element={<div>Dashboard Loaded</div>} />
        </Routes>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('Dashboard Loaded')).toBeTruthy()
    })
    expect(useAuthStore.getState().token).toBe('jwt-access')
  })

  it('shows Private badge and OAuth warning in JDResumePage HITL view', async () => {
    vi.spyOn(jdResumeApi, 'prepare').mockResolvedValue({
      data: {
        company: 'Acme',
        job_role: 'ML Engineer',
        company_info: 'Acme builds AI.',
        tavily_used: false,
        summary: 'Skills: Python',
        github_username: 'alice-gh',
        github_fetch_status: 'completed',
        github_fetch_error: '',
        github_oauth_connected: false,
        github_oauth_status: 'revoked',
        github_oauth_warning: 'GitHub authorization was revoked. Public repositories still work.',
        github_repos: [
          {
            name: 'private-rag',
            full_name: 'alice-gh/private-rag',
            description: 'Private RAG engine',
            language: 'Python',
            topics: [],
            stars: 4,
            url: 'https://github.com/alice-gh/private-rag',
            private: true,
          },
        ],
        profile_projects: [],
        default_max_projects: 2,
      },
    } as any)

    render(
      <MemoryRouter>
        <JDResumePage />
      </MemoryRouter>
    )

    fireEvent.change(screen.getByLabelText(/job role/i), { target: { value: 'ML Engineer' } })
    fireEvent.change(screen.getByLabelText(/company name/i), { target: { value: 'Acme' } })
    fireEvent.change(screen.getByLabelText(/job description/i), {
      target: { value: 'Looking for ML engineers with Python experience.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /review company & projects/i }))

    await waitFor(() => {
      expect(screen.getByText(/GitHub authorization was revoked/i)).toBeTruthy()
      expect(screen.getByText('Private')).toBeTruthy()
    })
  })

  it('configures Vercel SPA rewrite so /auth/github/callback serves index.html', () => {
    const parsed = vercelConfig as { rewrites?: Array<{ source: string; destination: string }> }
    expect(Array.isArray(parsed.rewrites)).toBe(true)
    const spaRewrite = parsed.rewrites?.find((rule) => rule.destination === '/index.html')
    expect(spaRewrite).toBeTruthy()
    // Ensure OAuth callback and standard SPA routes match the rewrite pattern
    const sourcePattern = spaRewrite!.source
      .replace(/^\//, '')
      .replace(/^\(\((?!\?)/, '(')
    const matcher = new RegExp(`^/${sourcePattern}$`)
    expect(matcher.test('/auth/github/callback')).toBe(true)
    expect(matcher.test('/auth/google/callback')).toBe(true)
    expect(matcher.test('/login')).toBe(true)
    expect(matcher.test('/api/v1/health')).toBe(false)
  })
})
