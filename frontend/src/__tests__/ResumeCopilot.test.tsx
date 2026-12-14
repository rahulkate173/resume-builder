import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ResumeChatbotDrawer from '@/components/copilot/ResumeChatbotDrawer'
import { copilotApi } from '@/api/client'
import { defaultResumeData, useResumeStore } from '@/store/useResumeStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('ResumeChatbotDrawer (AI Resume Copilot)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    Element.prototype.scrollIntoView = vi.fn()
    useResumeStore.setState({
      resume: {
        ...defaultResumeData,
        id: 'res-123',
        professional_summary: 'Backend developer with Python experience.',
        skills: ['Python', 'FastAPI'],
      },
      isDirty: false,
      showCopilot: false,
    })
  })

  it('restores persisted conversation history on reopen and applies patch previews to editor state', async () => {
    vi.spyOn(copilotApi, 'listThreads').mockResolvedValue({
      data: [
        {
          thread_id: 'copilot-thread-1',
          title: 'Low ATS Score Help',
          resume_id: 'res-123',
          message_count: 2,
          last_message: 'Add genuine missing skills in Profile.',
          created_at: '2026-12-10T10:00:00Z',
          updated_at: '2026-12-10T10:05:00Z',
        },
      ],
    } as any)

    vi.spyOn(copilotApi, 'getThread').mockResolvedValue({
      data: {
        thread_id: 'copilot-thread-1',
        title: 'Low ATS Score Help',
        resume_id: 'res-123',
        created_at: '2026-12-10T10:00:00Z',
        updated_at: '2026-12-10T10:05:00Z',
        messages: [
          {
            id: 'm1',
            role: 'user',
            content: 'Why is my ATS score low?',
            created_at: '2026-12-10T10:00:00Z',
            patches: [],
          },
          {
            id: 'm2',
            role: 'assistant',
            content: 'Missing keywords in your profile. Add genuine skills yourself.',
            created_at: '2026-12-10T10:01:00Z',
            model_used: 'openai/gpt-oss-120b',
            patches: [],
          },
        ],
      },
    } as any)

    vi.spyOn(copilotApi, 'chatStream').mockResolvedValue({
      thread_id: 'copilot-thread-1',
      message_id: 'm4',
      reply: 'Here is a tightened summary based on your profile.',
      model_used: 'openai/gpt-oss-120b',
      fallback_used: false,
      blocked: false,
      created_at: '2026-12-14T10:00:00Z',
      patches: [
        {
          id: 'patch-sum-1',
          section: 'professional_summary',
          title: 'Tighten summary for backend role',
          summary: 'Condensed to 1 concise sentence.',
          before: 'Backend developer with Python experience.',
          after: 'Backend engineer specializing in Python and FastAPI APIs.',
          patch_data: {
            professional_summary: 'Backend engineer specializing in Python and FastAPI APIs.',
          },
          status: 'pending',
        },
      ],
    })

    const patchStatusSpy = vi.spyOn(copilotApi, 'updatePatchStatus').mockResolvedValue({
      data: { status: 'applied' },
    } as any)

    render(<ResumeChatbotDrawer resumeId="res-123" />)

    fireEvent.click(screen.getByRole('button', { name: /open ai resume copilot/i }))

    await waitFor(() => {
      expect(screen.getByText('Why is my ATS score low?')).toBeTruthy()
      expect(screen.getByText(/Missing keywords in your profile/i)).toBeTruthy()
    })

    // Send a new message
    fireEvent.change(screen.getByLabelText(/ask ai resume copilot/i), {
      target: { value: 'Shorten my summary for a backend role' },
    })
    fireEvent.click(screen.getByRole('button', { name: /send message/i }))

    await waitFor(() => {
      expect(screen.getByText('Tighten summary for backend role')).toBeTruthy()
    })

    // Apply patch preview
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(useResumeStore.getState().resume.professional_summary).toBe(
        'Backend engineer specializing in Python and FastAPI APIs.'
      )
      expect(patchStatusSpy).toHaveBeenCalledWith('copilot-thread-1', 'patch-sum-1', 'applied')
      expect(screen.getByText(/Applied to resume/i)).toBeTruthy()
    })
  })
})
