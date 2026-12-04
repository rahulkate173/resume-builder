import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { BrowserRouter } from 'react-router-dom'
import UploadResumePage from '@/pages/UploadResumePage'
import { profileApi } from '@/api/client'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('UploadResumePage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('toggles Groq AI structuring and calls parseResume with useGroq=true', async () => {
    const parseSpy = vi.spyOn(profileApi, 'parseResume').mockResolvedValue({
      data: {
        parsed: {
          full_name: 'Rahul Kate',
          email: 'rahul@example.com',
          phone: '',
          location: '',
          linkedin: '',
          github: '',
          portfolio: '',
          professional_summary: '',
          skills: ['Python'],
          languages: [],
          education: [],
          experience: [],
          projects: [],
          certifications: [],
          achievements: [],
        },
        char_count: 120,
      },
    } as any)

    const { container } = render(
      <BrowserRouter>
        <UploadResumePage />
      </BrowserRouter>
    )

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    const file = new File(['Rahul Kate resume text content'], 'rahul_kate_resume.pdf', {
      type: 'application/pdf',
    })
    fireEvent.change(fileInput, { target: { files: [file] } })

    const toggle = screen.getByRole('switch', { name: /use groq ai for structuring/i })
    expect(toggle.getAttribute('aria-checked')).toBe('false')
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-checked')).toBe('true')

    const parseBtn = screen.getByRole('button', { name: /extract & map to profile/i })
    fireEvent.click(parseBtn)

    await waitFor(() => {
      expect(parseSpy).toHaveBeenCalledWith(file, false, true)
    })
  })
})
