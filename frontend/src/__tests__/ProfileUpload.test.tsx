import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { BrowserRouter } from 'react-router-dom'
import Profile from '@/pages/Profile'
import { profileApi } from '@/api/client'
import { defaultResumeData, useResumeStore } from '@/store/useResumeStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('Profile page resume upload', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useResumeStore.setState({
      resume: { ...defaultResumeData },
      isDirty: false,
      activeTab: 'personal',
    })
  })

  it('uploads old resume directly into profile and highlights blank fields for manual entry', async () => {
    vi.spyOn(profileApi, 'get').mockResolvedValue({
      data: {
        full_name: '',
        email: '',
        skills: [],
        experience: [],
        education: [],
        projects: [],
        certifications: [],
        achievements: [],
        languages: [],
        custom_links: [],
      },
    } as any)

    const parseSpy = vi.spyOn(profileApi, 'parseResume').mockResolvedValue({
      data: {
        applied: true,
        blank_fields: ['LeetCode', 'Certifications'],
        profile: {
          full_name: 'Rahul Kate',
          email: 'rahul@example.com',
          github: 'https://github.com/rahulkate173',
          github_username: 'rahulkate173',
          leetcode: '',
          skills: ['Python', 'FastAPI'],
          languages: [],
          education: [],
          experience: [],
          projects: [],
          certifications: [],
          achievements: [],
          custom_links: [],
        },
        parsed: {},
      },
    } as any)

    render(
      <BrowserRouter>
        <Profile />
      </BrowserRouter>
    )

    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1, name: /Resume profile/i })).toBeTruthy()
    })

    const fileInput = screen.getByTestId('profile-resume-file-input') as HTMLInputElement
    const file = new File(['Rahul Kate resume text content'], 'old_resume.txt', {
      type: 'text/plain',
    })
    fireEvent.change(fileInput, { target: { files: [file] } })

    await waitFor(() => {
      expect(parseSpy).toHaveBeenCalledWith(file, true, false)
    })

    await waitFor(() => {
      expect(screen.getByText(/Resume imported directly into your saved profile/i)).toBeTruthy()
      expect(screen.getByText(/LeetCode, Certifications/i)).toBeTruthy()
    })

    const state = useResumeStore.getState().resume
    expect(state.full_name).toBe('Rahul Kate')
    expect(state.github_username).toBe('rahulkate173')
    expect(state.leetcode).toBe('')
  })
})
