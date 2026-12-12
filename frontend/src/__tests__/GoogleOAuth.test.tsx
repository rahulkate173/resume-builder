import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import Login from '@/pages/Login'
import Register from '@/pages/Register'
import GoogleCallbackPage from '@/pages/GoogleCallbackPage'
import { authApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('Google OAuth frontend flows', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    window.sessionStorage.clear()
    useAuthStore.setState({ token: null, refreshToken: null, user: null })
  })

  it('renders Google sign-in on Login and Register pages and starts OAuth', async () => {
    vi.spyOn(authApi, 'githubConfig').mockResolvedValue({
      data: {
        enabled: true,
        login_scopes: ['read:user', 'user:email'],
        repo_scopes: ['repo'],
        login_explanation: 'Uses read-only identity scopes.',
        repo_explanation: 'Uses repo scope.',
      },
    } as any)

    vi.spyOn(authApi, 'googleConfig').mockResolvedValue({
      data: {
        enabled: true,
        login_scopes: ['openid', 'email', 'profile'],
        login_explanation: 'Uses basic identity scopes (openid, email, profile) to verify your Google account.',
      },
    } as any)

    const startSpy = vi.spyOn(authApi, 'googleStart').mockResolvedValue({
      data: {
        authorize_url: 'https://accounts.google.com/o/oauth2/v2/auth?client_id=test&state=gstate',
        state: 'gstate',
        requested_scopes: ['openid', 'email', 'profile'],
        scope_explanation: 'Identity only',
      },
    } as any)

    const originalLocation = window.location
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, origin: 'http://localhost:5173', assign: vi.fn() },
    })

    const { unmount } = render(
      <MemoryRouter>
        <Login backendStatus="online" />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText(/openid, email, profile/i)).toBeTruthy()
    })

    fireEvent.click(screen.getByRole('button', { name: /continue with google/i }))

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith('http://localhost:5173/auth/google/callback', '/dashboard')
      expect(window.location.assign).toHaveBeenCalledWith(
        'https://accounts.google.com/o/oauth2/v2/auth?client_id=test&state=gstate'
      )
    })

    unmount()

    render(
      <MemoryRouter>
        <Register />
      </MemoryRouter>
    )

    expect(screen.getByRole('button', { name: /continue with google/i })).toBeTruthy()

    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
  })

  it('completes Google login callback and surfaces OAuth errors cleanly', async () => {
    vi.spyOn(authApi, 'googleCallback').mockResolvedValueOnce({
      data: {
        access_token: 'google-jwt-access',
        refresh_token: 'google-jwt-refresh',
        token_type: 'bearer',
        expires_in: 3600,
        is_new_user: true,
        google_email: 'ada@gmail.com',
        name: 'Ada Lovelace',
        next_path: '/dashboard',
      },
    } as any)
    vi.spyOn(authApi, 'me').mockResolvedValueOnce({
      data: {
        id: 'u-google-1',
        username: 'ada',
        email: 'ada@gmail.com',
        auth_provider: 'google',
        google_email: 'ada@gmail.com',
      },
    } as any)

    render(
      <MemoryRouter initialEntries={['/auth/google/callback?code=gcode123&state=gstate1234']}>
        <Routes>
          <Route path="/auth/google/callback" element={<GoogleCallbackPage />} />
          <Route path="/dashboard" element={<div>Dashboard Ready</div>} />
        </Routes>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('Dashboard Ready')).toBeTruthy()
      expect(useAuthStore.getState().token).toBe('google-jwt-access')
      expect(useAuthStore.getState().user?.username).toBe('ada')
    })

    render(
      <MemoryRouter initialEntries={['/auth/google/callback?error=access_denied']}>
        <Routes>
          <Route path="/auth/google/callback" element={<GoogleCallbackPage />} />
        </Routes>
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText(/Google sign-in failed/i)).toBeTruthy()
    })
  })
})
