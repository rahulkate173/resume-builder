import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import Landing from '@/pages/Landing'
import ResumeLabStage from '@/components/landing/ResumeLabStage'
import Register from '@/pages/Register'
import Navbar from '@/components/Navbar'
import Dashboard from '@/pages/Dashboard'
import { resumeApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('gofunc-inspired UI redesign', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    window.localStorage.removeItem('app-theme')
    document.documentElement.classList.remove('dark', 'light')
    useAuthStore.setState({
      token: 'tok',
      refreshToken: 'ref',
      user: { id: 'u1', username: 'rahul', email: 'rahul@example.com' },
    })
  })

  it('renders clean header without green status dot and links Open studio to /login', () => {
    render(
      <MemoryRouter>
        <Landing backendStatus="online" />
      </MemoryRouter>
    )
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.getAllByText(/buildcv/i).length).toBeGreaterThan(0)
    const studioLinks = screen.getAllByRole('link', { name: /open studio/i })
    expect(studioLinks.length).toBeGreaterThan(0)
    expect(studioLinks.every((el) => el.getAttribute('href') === '/login')).toBe(true)
  })

  it('switches ResumeLabStage tabs and updates resume template presets', () => {
    render(<ResumeLabStage />)

    expect(screen.getByText(/ATS MONOCHROME/i)).toBeTruthy()
    expect(screen.getByText(/ATS 93/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Modern' }))
    expect(screen.getByText(/TECH MINIMAL/i)).toBeTruthy()
    expect(screen.getByText(/ATS 91/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: /agent trace/i }))
    expect(screen.getByText(/01 · web_search/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: /latex/i }))
    expect(screen.getByText(/resume_modern\.tex/i)).toBeTruthy()
    expect(screen.getByText(/\\section\{Selected Projects\}/i)).toBeTruthy()
  })

  it('renders Register in AuthShell with theme toggle', () => {
    render(
      <MemoryRouter>
        <Register />
      </MemoryRouter>
    )

    expect(screen.getByRole('heading', { name: /create account/i })).toBeTruthy()
    const toggle = screen.getByRole('button', { name: /switch to dark mode/i })
    fireEvent.click(toggle)
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(window.localStorage.getItem('app-theme')).toBe('dark')
  })

  it('highlights active route in Navbar and renders Dashboard GitHub Sync & JD cards', async () => {
    vi.spyOn(resumeApi, 'list').mockResolvedValue({ data: [] } as any)

    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <Navbar />
        <Dashboard />
      </MemoryRouter>
    )

    const dashLinks = screen.getAllByRole('link', { name: /dashboard/i })
    expect(dashLinks.some((el) => el.className.includes('border-[var(--gf-accent)]'))).toBe(true)

    await waitFor(() => {
      expect(screen.getByText(/GitHub Sync/i)).toBeTruthy()
      expect(screen.getByRole('link', { name: /Create with JD/i })).toBeTruthy()
      expect(screen.getByText(/Import Resume/i)).toBeTruthy()
    })
  })
})
