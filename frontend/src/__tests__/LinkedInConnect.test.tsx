import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import Profile from '@/pages/Profile'
import { githubOAuthApi, profileApi } from '@/api/client'
import { defaultResumeData, useResumeStore } from '@/store/useResumeStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('Profile LinkedIn Connect & New Sections', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useResumeStore.setState({
      resume: { ...defaultResumeData },
      isDirty: false,
      activeTab: 'personal',
    })
  })

  it('connects LinkedIn via profile URL, populates Achievements & Featured tabs, and disconnects cleanly', async () => {
    vi.spyOn(profileApi, 'get').mockResolvedValue({
      data: {
        full_name: 'Yashodeep Hundiwale',
        email: 'yasho@example.com',
        experience: [],
        education: [],
        projects: [],
        certifications: [],
        achievements: [],
        featured_posts: [],
        skills: [],
        languages: [],
      },
    } as any)

    vi.spyOn(profileApi, 'linkedinStatus').mockResolvedValue({
      data: {
        configured: true,
        connected: false,
        linkedin: '',
        linkedin_username: '',
        synced_at: null,
        import_counts: {},
      },
    } as any)

    vi.spyOn(githubOAuthApi, 'status').mockResolvedValue({
      data: {
        oauth_configured: false,
        connected: false,
        status: 'not_configured',
        status_reason: null,
        github_login: '',
        avatar_url: '',
        masked_token: '',
        token_fingerprint: '',
        granted_scopes: [],
        has_private_repo_access: false,
        selected_repos: [],
        connected_at: null,
        updated_at: null,
        revocation_url: 'https://github.com/settings/applications',
        retention_policy: '',
      },
    } as any)

    const scrapeSpy = vi.spyOn(profileApi, 'linkedinScrape').mockResolvedValue({
      data: {
        status: 'success',
        cached: false,
        applied: true,
        linkedin_url: 'https://www.linkedin.com/in/yashodeep-hundiwale-609029280',
        linkedin_username: 'yashodeep-hundiwale-609029280',
        synced_at: '2026-12-12T12:00:00Z',
        counts: {
          experience: 1,
          education: 2,
          projects: 1,
          certifications: 1,
          achievements: 1,
          featured_posts: 1,
          skills: 3,
        },
        imported: {},
        profile: {
          full_name: 'Yashodeep Hundiwale',
          email: 'yasho@example.com',
          linkedin: 'https://www.linkedin.com/in/yashodeep-hundiwale-609029280',
          linkedin_username: 'yashodeep-hundiwale-609029280',
          experience: [
            {
              company: 'GirlScript Summer of Code',
              role: 'Contributor',
              duration: 'Jul 2025 – Oct 2025',
              location: 'Remote',
              bullets: ['Built backend APIs with FastAPI'],
            },
          ],
          education: [],
          projects: [],
          certifications: [
            {
              name: 'OCI GenAI Professional',
              issuer: 'Oracle',
              date: 'Sep 2025',
              link: '',
            },
          ],
          achievements: [
            {
              title: 'Oracle Certified Data Science Professional 2025',
              description: 'Issued by Senior Vice President · Aug 2025',
            },
          ],
          featured_posts: [
            {
              title: 'WebWale - Web Design and Development Agency',
              subtitle: 'webwale.web.app',
              description: '',
              url: 'https://www.linkedin.com/feed/update/urn:li:activity:7458131148280557568',
            },
          ],
          skills: ['Python', 'FastAPI', 'LangChain'],
          languages: [],
        },
      },
    } as any)

    const disconnectSpy = vi.spyOn(profileApi, 'linkedinDisconnect').mockResolvedValue({
      data: { disconnected: true, message: 'Disconnected' },
    } as any)

    render(
      <MemoryRouter>
        <Profile />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /connect linkedin/i })).toBeTruthy()
    })

    // Achievements and Featured tabs are visible in FormEditor
    expect(screen.getByRole('button', { name: /achievements/i })).toBeTruthy()
    expect(screen.getByRole('button', { name: /featured/i })).toBeTruthy()

    fireEvent.change(screen.getByLabelText(/linkedin profile url/i), {
      target: { value: 'https://www.linkedin.com/in/yashodeep-hundiwale-609029280' },
    })
    fireEvent.click(screen.getByRole('button', { name: /connect linkedin/i }))

    await waitFor(() => {
      expect(scrapeSpy).toHaveBeenCalledWith({
        linkedin_url: 'https://www.linkedin.com/in/yashodeep-hundiwale-609029280',
        apply: true,
        merge: true,
        force_refresh: false,
      })
      expect(screen.getByText(/Connected @yashodeep-hundiwale-609029280/i)).toBeTruthy()
    })

    // Switch to Achievements tab and verify imported achievement + cert appear
    fireEvent.click(screen.getByRole('button', { name: /^achievements$/i }))
    expect(screen.getByDisplayValue('Oracle Certified Data Science Professional 2025')).toBeTruthy()
    expect(screen.getByDisplayValue('OCI GenAI Professional')).toBeTruthy()

    // Switch to Featured tab and verify imported featured post appears
    fireEvent.click(screen.getByRole('button', { name: /^featured$/i }))
    expect(screen.getByDisplayValue('WebWale - Web Design and Development Agency')).toBeTruthy()

    // Disconnect LinkedIn
    fireEvent.click(screen.getByRole('button', { name: /^disconnect$/i }))
    await waitFor(() => {
      expect(disconnectSpy).toHaveBeenCalled()
    })
  })
})
