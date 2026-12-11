import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { BrowserRouter } from 'react-router-dom'
import JDResumePage from '@/pages/JDResumePage'
import { jdResumeApi } from '@/api/client'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('JDResumePage Human-in-the-Loop verification', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('lets user verify company info, untick/tick GitHub projects within max limit, and approve generation', async () => {
    const prepareSpy = vi.spyOn(jdResumeApi, 'prepare').mockResolvedValue({
      data: {
        company: 'Concpt',
        job_role: 'ML Engineer',
        company_info: 'Concpt builds Small Language Models.',
        tavily_used: true,
        summary: 'Skills: Python, PyTorch\nFocus: SLMs\nProduct: Concpt',
        github_username: 'rahulkate173',
        github_fetch_status: 'completed',
        github_fetch_error: '',
        profile_projects: [
          { name: 'Saved Project A', tech_stack: 'Python', bullets: ['Built A'] },
          { name: 'Saved Project B', tech_stack: 'PyTorch', bullets: ['Built B'] },
        ],
        github_repos: [
          {
            name: 'gh-slm-repo',
            description: 'SLM confidence gating',
            language: 'Python',
            topics: ['llm'],
            stars: 12,
            url: 'https://github.com/rahulkate173/gh-slm-repo',
            relevance_score: 3,
          },
          {
            name: 'gh-ocr-repo',
            description: 'OCR pipeline',
            language: 'Python',
            topics: [],
            stars: 4,
            url: 'https://github.com/rahulkate173/gh-ocr-repo',
            relevance_score: 1,
          },
        ],
        default_max_projects: 2,
      },
    } as any)

    const streamSpy = vi.spyOn(jdResumeApi, 'streamGenerate').mockResolvedValue({
      type: 'done',
      resume_id: 'res-123',
      review_score: 88,
      iterations: 1,
      pdf_success: true,
      repos_used: 1,
    })

    render(
      <BrowserRouter>
        <JDResumePage />
      </BrowserRouter>
    )

    fireEvent.change(screen.getByLabelText(/job role/i), { target: { value: 'ML Engineer' } })
    fireEvent.change(screen.getByLabelText(/company name/i), { target: { value: 'Concpt' } })
    fireEvent.change(screen.getByLabelText(/job description/i), {
      target: { value: 'Looking for Python and PyTorch SLM research engineers.' },
    })

    fireEvent.click(screen.getByRole('button', { name: /review company & projects/i }))

    await waitFor(() => {
      expect(prepareSpy).toHaveBeenCalledTimes(1)
      expect(screen.getByText(/verify company info/i)).toBeTruthy()
    })

    // Initially 2 saved profile projects are ticked (2 / 2 selected), so gh-slm-repo is disabled
    const checkboxes = screen.getAllByRole('checkbox') as HTMLInputElement[]
    expect(checkboxes).toHaveLength(4)
    expect(checkboxes[0].checked).toBe(true)
    expect(checkboxes[1].checked).toBe(true)
    expect(checkboxes[2].checked).toBe(false)
    expect(checkboxes[2].disabled).toBe(true)

    // Untick Saved Project A, then tick gh-slm-repo
    fireEvent.click(checkboxes[0])
    expect(checkboxes[2].disabled).toBe(false)
    fireEvent.click(checkboxes[2])
    expect(checkboxes[2].checked).toBe(true)

    // Raise max projects to 3 and tick gh-ocr-repo too
    fireEvent.change(screen.getByLabelText(/max projects/i), { target: { value: '3' } })
    expect(checkboxes[3].disabled).toBe(false)
    fireEvent.click(checkboxes[3])
    expect(checkboxes[3].checked).toBe(true)

    // Edit company info and approve
    fireEvent.change(screen.getByLabelText(/company intel/i), {
      target: { value: 'Verified Concpt AI lab info.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /approve & generate resume/i }))

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1)
    })

    const hitlArgs = streamSpy.mock.calls[0][6]
    expect(hitlArgs?.verifiedCompanyInfo).toBe('Verified Concpt AI lab info.')
    expect(hitlArgs?.maxProjects).toBe(3)
    expect(hitlArgs?.selectedProfileProjects?.map((p) => p.name)).toEqual(['Saved Project B'])
    expect(hitlArgs?.selectedGithubRepos?.map((r) => r.name)).toEqual([
      'gh-slm-repo',
      'gh-ocr-repo',
    ])
  })

  it('passes optional company website URL when provided and allows generation without one', async () => {
    const prepareSpy = vi.spyOn(jdResumeApi, 'prepare').mockResolvedValue({
      data: {
        company: 'Stripe',
        company_url: 'https://stripe.com',
        job_role: 'Backend Engineer',
        company_info: 'Stripe builds financial infrastructure.',
        tavily_used: true,
        summary: 'Skills: Python, Go',
        github_username: '',
        github_fetch_status: 'skipped',
        github_fetch_error: '',
        profile_projects: [],
        github_repos: [],
        default_max_projects: 2,
      },
    } as any)

    const streamSpy = vi.spyOn(jdResumeApi, 'streamGenerate').mockResolvedValue({
      type: 'done',
      resume_id: 'res-url-1',
      review_score: 90,
      iterations: 1,
      pdf_success: true,
      repos_used: 0,
    })

    render(
      <BrowserRouter>
        <JDResumePage />
      </BrowserRouter>
    )

    fireEvent.change(screen.getByLabelText(/job role/i), { target: { value: 'Backend Engineer' } })
    fireEvent.change(screen.getByLabelText(/company name/i), { target: { value: 'Stripe' } })
    fireEvent.change(screen.getByLabelText(/company website url/i), {
      target: { value: 'https://stripe.com' },
    })
    fireEvent.change(screen.getByLabelText(/job description/i), {
      target: { value: 'Build reliable distributed payment APIs in Python and Go.' },
    })

    fireEvent.click(screen.getByRole('button', { name: /review company & projects/i }))

    await waitFor(() => {
      expect(prepareSpy).toHaveBeenCalledWith(
        'Backend Engineer',
        'Stripe',
        'Build reliable distributed payment APIs in Python and Go.',
        'https://stripe.com'
      )
    })

    fireEvent.click(screen.getByRole('button', { name: /approve & generate resume/i }))
    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1)
    })
    expect(streamSpy.mock.calls[0][6]?.companyUrl).toBe('https://stripe.com')
  })
})
