import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { BrowserRouter } from 'react-router-dom'
import Navbar from '@/components/Navbar'
import Secrets from '@/pages/Secrets'
import { secretsApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

vi.mock('react-hot-toast', () => ({
  default: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

describe('Navbar & Secrets page', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useAuthStore.setState({
      token: 'test-token',
      refreshToken: 'refresh-token',
      user: { id: 'u1', username: 'testuser', email: 'test@example.com' },
    })
  })

  it('renders Secrets link beside Profile in Navbar', () => {
    render(
      <BrowserRouter>
        <Navbar />
      </BrowserRouter>
    )
    const profileLink = screen.getByRole('link', { name: /profile/i })
    const secretsLink = screen.getByRole('link', { name: /secrets/i })
    expect(profileLink.getAttribute('href')).toBe('/profile')
    expect(secretsLink.getAttribute('href')).toBe('/secrets')
  })

  it('renders blocked state, observability chart, and lets user replace key', async () => {
    const blockedSecret = {
      has_key: true,
      masked_key: 'AIza••••1111',
      key_fingerprint: 'fp1111',
      label: 'Free Key #1',
      status: 'blocked' as const,
      blocked_at: '2026-12-03T10:00:00',
      block_reason: '429 RESOURCE_EXHAUSTED: Free tier quota exceeded',
      block_count: 1,
      free_tier_token_limit: 1000,
      tokens_consumed_current_key: 650,
      requests_current_key: 3,
      model: 'gemini-3.5-flash',
      server_fallback_available: false,
      updated_at: '2026-12-03T10:00:00',
    }

    const activeSecret = {
      ...blockedSecret,
      masked_key: 'AIza••••2222',
      key_fingerprint: 'fp2222',
      label: 'Fresh Key #2',
      status: 'active' as const,
      blocked_at: null,
      block_reason: null,
      block_count: 0,
      tokens_consumed_current_key: 0,
      requests_current_key: 0,
    }

    const obsData = {
      summary: {
        total_tokens: 650,
        prompt_tokens: 450,
        completion_tokens: 200,
        current_key_tokens: 650,
        current_key_requests: 3,
        total_requests: 3,
        successful_requests: 2,
        blocked_events_count: 1,
        key_status: 'blocked' as const,
        blocked_at: '2026-12-03T10:00:00',
        block_reason: '429 RESOURCE_EXHAUSTED: Free tier quota exceeded',
        free_tier_token_limit: 1000,
        quota_used_percent: 65,
        key_fingerprint: 'fp1111',
        masked_key: 'AIza••••1111',
        label: 'Free Key #1',
      },
      timeline: [
        {
          timestamp: '2026-12-03T09:50:00',
          label: '12/03 09:50',
          prompt_tokens: 250,
          completion_tokens: 100,
          total_tokens: 350,
          cumulative_tokens: 350,
          status: 'success' as const,
          agent: 'jd_generate',
          key_fingerprint: 'fp1111',
          masked_key: 'AIza••••1111',
          block_reason: null,
          latency_ms: 420,
        },
        {
          timestamp: '2026-12-03T09:55:00',
          label: '12/03 09:55',
          prompt_tokens: 200,
          completion_tokens: 100,
          total_tokens: 300,
          cumulative_tokens: 650,
          status: 'success' as const,
          agent: 'bullet_rewriter',
          key_fingerprint: 'fp1111',
          masked_key: 'AIza••••1111',
          block_reason: null,
          latency_ms: 310,
        },
        {
          timestamp: '2026-12-03T10:00:00',
          label: '12/03 10:00',
          prompt_tokens: 0,
          completion_tokens: 0,
          total_tokens: 0,
          cumulative_tokens: 650,
          status: 'blocked' as const,
          agent: 'jd_summary',
          key_fingerprint: 'fp1111',
          masked_key: 'AIza••••1111',
          block_reason: '429 RESOURCE_EXHAUSTED: Free tier quota exceeded',
          latency_ms: 115,
        },
      ],
      by_agent: [
        {
          agent: 'jd_generate',
          total_tokens: 350,
          prompt_tokens: 250,
          completion_tokens: 100,
          requests: 1,
          blocked_count: 0,
        },
      ],
      key_history: [
        {
          key_fingerprint: 'fp1111',
          masked_key: 'AIza••••1111',
          label: 'Free Key #1',
          status: 'blocked' as const,
          tokens_consumed: 650,
          prompt_tokens: 450,
          completion_tokens: 200,
          requests: 3,
          blocked_count: 1,
          blocked_at: '2026-12-03T10:00:00',
          block_reason: '429 RESOURCE_EXHAUSTED: Free tier quota exceeded',
          last_used_at: '2026-12-03T10:00:00',
        },
      ],
    }

    const getGeminiSpy = vi.spyOn(secretsApi, 'getGemini').mockResolvedValue({ data: blockedSecret } as any)
    vi.spyOn(secretsApi, 'getObservability').mockResolvedValue({ data: obsData } as any)
    vi.spyOn(secretsApi, 'getGroq').mockResolvedValue({
      data: {
        has_key: false,
        masked_key: '',
        key_fingerprint: '',
        label: '',
        status: 'not_configured',
        blocked_at: null,
        block_reason: null,
        block_count: 0,
        model: 'meta-llama/llama-prompt-guard-2-86m',
        server_fallback_available: false,
        updated_at: null,
      },
    } as any)
    const saveGeminiSpy = vi.spyOn(secretsApi, 'saveGemini').mockResolvedValue({ data: activeSecret } as any)

    render(
      <BrowserRouter>
        <Secrets />
      </BrowserRouter>
    )

    await waitFor(() => {
      expect(screen.getByText(/Current Gemini API key is blocked/i)).toBeTruthy()
    })

    expect(screen.getByRole('img', { name: /Gemini token consumption and block timeline chart/i })).toBeTruthy()
    expect(screen.getAllByText(/AIza••••1111/).length).toBeGreaterThanOrEqual(1)

    fireEvent.click(screen.getByRole('button', { name: /Edit \/ Replace Key/i }))

    const input = screen.getByLabelText(/New Gemini API Key/i)
    fireEvent.change(input, { target: { value: 'AIzaSyNewRotatedKey2222' } })
    fireEvent.change(screen.getAllByLabelText(/Key Label/i)[0], { target: { value: 'Fresh Key #2' } })

    getGeminiSpy.mockResolvedValue({ data: activeSecret } as any)
    const submitBtn = screen.getByRole('button', { name: /Save Changes & Start Again/i })
    expect(submitBtn.closest('form')?.checkValidity()).toBe(true)
    fireEvent.click(submitBtn)

    await waitFor(() => {
      expect(saveGeminiSpy).toHaveBeenCalledWith({
        api_key: 'AIzaSyNewRotatedKey2222',
        label: 'Fresh Key #2',
        model: 'gemini-3.5-flash',
        free_tier_token_limit: 1000,
      })
    })
  })
})
