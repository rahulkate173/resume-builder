import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { BrowserRouter } from 'react-router-dom'
import Landing from '@/pages/Landing'
import AsciiResumeArt, { BACKEND_HEALTH_URL } from '@/components/landing/AsciiResumeArt'

const mockBackendStatus = 'online' as const

describe('Landing page', () => {
  it('renders the pixel-font hero headline with highlighted keywords', () => {
    render(
      <BrowserRouter>
        <Landing backendStatus={mockBackendStatus} />
      </BrowserRouter>
    )
    const heading = screen.getByRole('heading', { level: 1 })
    expect(heading.textContent).toMatch(/AI\s+resumes\./i)
    expect(heading.textContent).toMatch(/Made\s+verifiable\./i)
    expect(screen.getByText('resumes').className).toContain('hero-pixel-highlight')
    expect(screen.getByText('verifiable').className).toContain('hero-pixel-highlight')
  })

  it('wires Open studio and Sync GitHub CTAs to app routes', () => {
    render(
      <BrowserRouter>
        <Landing backendStatus={mockBackendStatus} />
      </BrowserRouter>
    )
    const primaryCta = document.getElementById('cta-get-started')
    expect(primaryCta).toBeTruthy()
    expect(primaryCta?.getAttribute('href')).toBe('/login')
    expect(screen.getByRole('link', { name: /sync github/i }).getAttribute('href')).toBe('/profile')
  })

  it('supports interactive template pills, guide rows, and workflow tabs', () => {
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    })

    render(
      <BrowserRouter>
        <Landing backendStatus={mockBackendStatus} />
      </BrowserRouter>
    )

    // Inside the studio template pills
    expect(screen.getByText(/Executive Monochrome/i)).toBeTruthy()
    fireEvent.click(screen.getByRole('tab', { name: /AI \/ ML Research/i }))
    expect(screen.getByText(/Classic Serif Academic/i)).toBeTruthy()
    expect(screen.getByText(/96% JD Match/i)).toBeTruthy()

    // 3-column diagnostics & guides
    expect(screen.getByText(/Find the gap/i)).toBeTruthy()
    expect(screen.getByText(/Follow the keywords/i)).toBeTruthy()
    expect(screen.getByText(/Test your tailoring/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /GitHub Auto-Sync/i }))
    expect(screen.getByText(/caches repository READMEs/i)).toBeTruthy()

    // Developer workflow tabs
    fireEvent.click(screen.getByRole('tab', { name: /GitHub OAuth/i }))
    expect(screen.getByText(/POST \/api\/v1\/auth\/github\/start/i)).toBeTruthy()
    expect(screen.getByText(/buildcv compiled in 420 ms/i)).toBeTruthy()
  })

  it('links to GitHub star pill and lets visitors switch themes from the footer', () => {
    window.localStorage.removeItem('app-theme')
    render(
      <BrowserRouter>
        <Landing backendStatus={mockBackendStatus} />
      </BrowserRouter>
    )

    expect(screen.getByRole('link', { name: 'Star BuildCV on GitHub' }).getAttribute('href')).toBe(
      'https://github.com/rahulkate173/resume-builder'
    )

    fireEvent.click(screen.getAllByRole('button', { name: 'Switch to dark mode' })[0])
    expect(screen.getAllByRole('button', { name: 'Switch to light mode' }).length).toBeGreaterThan(0)
    expect(window.localStorage.getItem('app-theme')).toBe('dark')
  })

  it('renders halftone canvas animation, pause toggle, and green live dot for the Render backend', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'healthy' }),
    } as Response)

    const { rerender } = render(<AsciiResumeArt />)

    expect(screen.getByLabelText('Halftone resume silhouette animation')).toBeTruthy()

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(BACKEND_HEALTH_URL, { method: 'GET' })
      expect(screen.getByTestId('backend-live-dot').className).toContain('bg-emerald-500')
    })
    expect(screen.getByText('live')).toBeTruthy()

    const pauseBtn = screen.getByRole('button', { name: 'Pause animation' })
    fireEvent.click(pauseBtn)
    expect(screen.getByRole('button', { name: 'Play animation' })).toBeTruthy()

    rerender(<AsciiResumeArt backendStatus="offline" />)
    expect(screen.getByTestId('backend-live-dot').className).toContain('bg-red-500')
    expect(screen.getByText('offline')).toBeTruthy()

    fetchSpy.mockRestore()
  })
})
