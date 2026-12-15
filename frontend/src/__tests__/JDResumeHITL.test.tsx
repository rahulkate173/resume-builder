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

  it('allows reviewing work experience, editing skills, entering prompt, and recovering from verifier failure HITL', async () => {
    vi.spyOn(jdResumeApi, 'prepare').mockResolvedValue({
      data: {
        company: 'Acme',
        job_role: 'AI Engineer',
        company_info: 'Acme builds AI agents.',
        tavily_used: true,
        summary: 'Skills: Python, LangGraph',
        github_username: 'dev',
        github_fetch_status: 'completed',
        github_fetch_error: '',
        profile_projects: [],
        profile_experience: [
          { company: 'OldCo', role: 'Intern', bullets: ['Built scripts'] },
          { company: 'CloudCo', role: 'SWE', bullets: ['Built LangGraph pipelines'] },
        ],
        profile_skills: ['Python', 'Docker'],
        github_repos: [],
        default_max_projects: 2,
      },
    } as any)

    const streamSpy = vi.spyOn(jdResumeApi, 'streamGenerate').mockResolvedValue({
      type: 'hitl_required',
      thread_id: 'thread-fail-1',
      message: 'Verification failed — verify content and retry with a new prompt.',
      hitl_payload: {
        stage: 'verification_failed',
        feedback: 'ATS score 70/100 below threshold.',
        plan: {
          chosen_profile_projects: [],
          chosen_github_repos: [],
          work_experience: [{ company: 'CloudCo', role: 'SWE', bullets: ['Built LangGraph pipelines'] }],
          skills: ['Python', 'Docker', 'LangGraph'],
          max_projects: 2,
        },
      },
    })

    const resumeSpy = vi.spyOn(jdResumeApi, 'resumeHitl').mockResolvedValue({
      type: 'done',
      resume_id: 'res-recovered-1',
      review_score: 91,
      iterations: 1,
      pdf_success: true,
      repos_used: 0,
    })

    render(
      <BrowserRouter>
        <JDResumePage />
      </BrowserRouter>
    )

    fireEvent.change(screen.getByLabelText(/job role/i), { target: { value: 'AI Engineer' } })
    fireEvent.change(screen.getByLabelText(/company name/i), { target: { value: 'Acme' } })
    fireEvent.change(screen.getByLabelText(/job description/i), {
      target: { value: 'Build multi-agent LangGraph Python systems.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /review company & projects/i }))

    await waitFor(() => {
      expect(screen.getByText(/work experience/i)).toBeTruthy()
    })

    const checkboxes = screen.getAllByRole('checkbox') as HTMLInputElement[]
    expect(checkboxes).toHaveLength(2)
    fireEvent.click(checkboxes[0]) // untick OldCo

    fireEvent.change(screen.getByLabelText(/skills to highlight/i), {
      target: { value: 'Python, Docker, LangGraph' },
    })
    fireEvent.change(screen.getByLabelText(/human feedback/i), {
      target: { value: 'Focus on CloudCo' },
    })
    fireEvent.change(screen.getByLabelText(/prompt for building resume in latex/i), {
      target: { value: 'Prioritize LangGraph agents' },
    })
    fireEvent.click(screen.getByRole('button', { name: /approve & generate resume/i }))

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1)
      expect(screen.getByText(/verifier agent requested content verification/i)).toBeTruthy()
    })

    const firstHitlArgs = streamSpy.mock.calls[0][6]
    expect(firstHitlArgs?.selectedExperience?.map((e) => e.company)).toEqual(['CloudCo'])
    expect(firstHitlArgs?.selectedSkills).toEqual(['Python', 'Docker', 'LangGraph'])
    expect(firstHitlArgs?.humanFeedback).toBe('Focus on CloudCo')
    expect(firstHitlArgs?.userPrompt).toBe('Prioritize LangGraph agents')

    // Now retry with a new prompt after verifier failure
    fireEvent.change(screen.getByLabelText(/prompt for building resume in latex/i), {
      target: { value: 'Add quantized throughput metrics from CloudCo' },
    })
    fireEvent.click(screen.getByRole('button', { name: /approve & generate resume/i }))

    await waitFor(() => {
      expect(resumeSpy).toHaveBeenCalledTimes(1)
      expect(screen.getByText(/resume generated!/i)).toBeTruthy()
    })
    expect(resumeSpy.mock.calls[0][0].thread_id).toBe('thread-fail-1')
    expect(resumeSpy.mock.calls[0][0].user_prompt).toBe('Add quantized throughput metrics from CloudCo')
  })

  it('renders loading card with theme tokens, 0% empty progress bar, no empty steps box, and themed completion card', async () => {
    let emitStep: ((step: Record<string, unknown>) => void) | undefined
    let resolveStream!: (val: Record<string, unknown>) => void

    vi.spyOn(jdResumeApi, 'streamGenerate').mockImplementation(
      (_role, _company, _jd, onStep) => {
        emitStep = onStep
        return new Promise((resolve) => {
          resolveStream = resolve
        })
      }
    )

    render(
      <BrowserRouter>
        <JDResumePage />
      </BrowserRouter>
    )

    fireEvent.change(screen.getByLabelText(/job role/i), { target: { value: 'Backend Engineer' } })
    fireEvent.change(screen.getByLabelText(/company name/i), { target: { value: 'Stripe' } })
    fireEvent.change(screen.getByLabelText(/job description/i), {
      target: { value: 'Build Python and FastAPI payment services.' },
    })

    fireEvent.click(screen.getByRole('button', { name: /skip review & generate directly/i }))

    const loadingCard = await screen.findByTestId('pipeline-loading-card')
    expect(loadingCard.className).toContain('bg-[var(--gf-surface)]')
    expect(loadingCard.className).toContain('border-[var(--gf-line)]')
    expect(loadingCard.querySelector('.skeleton')).toBeNull()

    const fill = screen.getByTestId('pipeline-progress-fill')
    expect(fill.style.width).toBe('0%')

    // No empty steps container before any steps arrive
    expect(screen.queryByText(/Tavily Web Search/i)).toBeNull()

    // Progress updates smoothly to 45% with skipped web_search event
    emitStep?.({
      agent: 'web_search',
      message: '⚠️ Web search skipped; using job description context for Stripe.',
      percent: 45,
      status: 'skipped',
    })

    await waitFor(() => {
      expect(screen.getByTestId('pipeline-progress-fill').style.width).toBe('45%')
      expect(screen.getByText(/Web search skipped/i)).toBeTruthy()
    })

    // Emitting a model-busy exponential backoff step shows retry badge & keeps bar monotonic
    emitStep?.({
      agent: 'generate',
      message: '⏳ Gemini (gemini-3.5-flash) busy — exponential backoff 3.0s (retry 2/4)…',
      percent: 52,
      status: 'running',
      data: {
        retrying: true,
        provider: 'gemini',
        attempt: 2,
        max_attempts: 4,
        delay_seconds: 3,
      },
    })

    await waitFor(() => {
      expect(screen.getByTestId('pipeline-progress-fill').style.width).toBe('52%')
      expect(screen.getByTestId('pipeline-retry-badge').textContent).toContain('Backoff 3s (2/4)')
    })

    resolveStream({
      type: 'done',
      resume_id: 'res-theme-1',
      review_score: 89,
      iterations: 1,
      pdf_success: true,
      repos_used: 2,
      page_count: 1,
    })

    const summaryCard = await screen.findByTestId('pipeline-summary-card')
    expect(summaryCard.className).toContain('bg-[var(--gf-surface)]')
    expect(summaryCard.className).toContain('border-[var(--gf-line)]')
    expect(screen.getByText(/1 page/i)).toBeTruthy()
  })
})
