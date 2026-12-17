import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import Navbar from '@/components/Navbar'
import YourTemplatesPage from '@/pages/YourTemplatesPage'
import ResumeFormatSelector from '@/components/editor/ResumeFormatSelector'
import { templatesApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
  }),
}))

describe('Your Templates feature & template selection integration', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useAuthStore.setState({
      token: 'tok',
      refreshToken: 'ref',
      user: { id: 'u1', username: 'test', email: 'test@example.com' },
    })
  })

  it('shows Your Templates link in Navbar and generates a custom template with preview', async () => {
    vi.spyOn(templatesApi, 'listCustom').mockResolvedValue({
      data: { templates: [], total: 0 },
    } as any)

    const generatedTemplate = {
      key: 'custom-abc123',
      label: 'Stripe Clean Navy',
      name: 'Stripe Clean Navy',
      tag: 'Modern',
      tags: ['Custom', 'Modern'],
      description: 'Reconstructed from copied resume text.',
      source: 'custom' as const,
      source_type: 'text' as const,
      page: 0,
      documentclass: 'article',
      thumbnail_url: 'data:image/webp;base64,UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=',
      has_latex: true,
      has_pdf: true,
      compiled_ok: true,
      model_used: 'llama-3.3-70b-versatile',
      latex_source: '\\documentclass{article}\\begin{document}{{NAME}}\\end{document}',
    }

    const generateSpy = vi
      .spyOn(templatesApi, 'generateCustom')
      .mockResolvedValue({ data: generatedTemplate } as any)
    vi.spyOn(templatesApi, 'getCustom').mockResolvedValue({ data: generatedTemplate } as any)

    render(
      <MemoryRouter initialEntries={['/templates']}>
        <Navbar />
        <YourTemplatesPage />
      </MemoryRouter>
    )

    const navLink = screen.getByRole('link', { name: /your templates/i })
    expect(navLink.getAttribute('href')).toBe('/templates')

    // Switch to Copied Text mode and paste resume text
    fireEvent.click(screen.getByRole('button', { name: /copied text/i }))
    const textInput = screen.getByLabelText(/copied resume text/i)
    fireEvent.change(textInput, { target: { value: 'Alex Morgan\nStaff Software Engineer' } })
    fireEvent.change(screen.getByLabelText(/template name/i), {
      target: { value: 'Stripe Clean Navy' },
    })

    fireEvent.click(screen.getByRole('button', { name: /generate latex template with groq/i }))

    await waitFor(() => {
      expect(generateSpy).toHaveBeenCalledTimes(1)
    })

    expect(await screen.findByText(/Saved Custom Templates \(1\)/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: /use in jd resume/i })).toBeTruthy()

    // Inspect LaTeX Source tab
    fireEvent.click(screen.getByRole('button', { name: /latex source/i }))
    const latexEditor = await screen.findByLabelText(/custom template latex source/i)
    expect((latexEditor as HTMLTextAreaElement).value).toContain('\\documentclass{article}')
  })

  it('exposes Your Templates option and preview inside ResumeFormatSelector and modal', async () => {
    const customItem = {
      key: 'custom-xyz789',
      label: 'My Saved Layout',
      name: 'My Saved Layout',
      tag: 'Custom',
      description: 'Saved from online screenshot.',
      source: 'custom' as const,
      page: 0,
      documentclass: 'article',
      thumbnail_url: 'data:image/webp;base64,UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=',
      has_latex: true,
    }

    vi.spyOn(templatesApi, 'list').mockResolvedValue({
      data: {
        built_in: [
          {
            key: 'executive',
            label: 'Executive',
            name: 'Executive Monochrome',
            tag: 'ATS',
            description: 'ATS single column',
            source: 'built_in',
            page: 0,
          },
        ],
        overleaf: [],
        custom: [customItem],
        total: 2,
      },
    } as any)

    function SelectorHarness() {
      const [val, setVal] = useState('executive')
      return (
        <MemoryRouter>
          <ResumeFormatSelector id="jd-template" value={val} onChange={setVal} />
          <span data-testid="selected-template">{val}</span>
        </MemoryRouter>
      )
    }

    render(<SelectorHarness />)

    const yourTemplatesBtn = await screen.findByRole('button', { name: /your templates \(1\)/i })
    fireEvent.click(yourTemplatesBtn)

    const dialog = await screen.findByRole('dialog', { name: /resume format gallery and preview/i })
    expect(dialog).toBeTruthy()
    expect((await within(dialog).findAllByText('My Saved Layout')).length).toBeGreaterThan(0)

    // Preview then select the custom template
    const previewBtns = within(dialog).getAllByRole('button', { name: /^preview$/i })
    fireEvent.click(previewBtns[previewBtns.length - 1])
    expect(await within(dialog).findByText(/^Your Template · Custom$/i)).toBeTruthy()

    fireEvent.click(within(dialog).getByRole('button', { name: /use this format/i }))
    expect(screen.getByTestId('selected-template').textContent).toBe('custom-xyz789')
  })
})
