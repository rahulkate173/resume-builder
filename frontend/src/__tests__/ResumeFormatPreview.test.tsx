import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import ResumeFormatSelector from '@/components/editor/ResumeFormatSelector'
import { templatesApi } from '@/api/client'

function Harness() {
  const [value, setValue] = useState('executive')
  return (
    <div>
      <ResumeFormatSelector id="jd-template" value={value} onChange={setValue} />
      <span data-testid="selected-key">{value}</span>
    </div>
  )
}

describe('ResumeFormatSelector & Preview Modal', () => {
  it('allows previewing the selected format and browsing/selecting another format', async () => {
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
          {
            key: 'modern',
            label: 'Modern',
            name: 'Modern Tech Minimal',
            tag: 'Tech',
            description: 'Modern minimal layout',
            source: 'built_in',
            page: 0,
          },
        ],
        overleaf: [
          {
            key: 'ol-cnpkkjdkyhhw',
            label: 'Simple Hipster CV',
            name: 'Simple Hipster CV',
            tag: 'Top Pick',
            description: 'Modern CV with sidebar',
            source: 'overleaf',
            page: 1,
            overleaf_id: 'cnpkkjdkyhhw',
            author: 'Sarah Lang',
            documentclass: 'simplehipstercv',
          },
        ],
        total: 3,
      },
    } as any)

    render(<Harness />)

    expect(screen.getByLabelText(/resume format/i)).toBeTruthy()
    expect(screen.getByTestId('selected-key').textContent).toBe('executive')

    // Click Browse All button to open gallery + preview modal
    fireEvent.click(screen.getByRole('button', { name: /browse all/i }))

    expect(await screen.findByRole('dialog', { name: /resume format gallery and preview/i })).toBeTruthy()

    // Search for Simple Hipster CV from Overleaf page 1
    const searchInput = screen.getByLabelText(/search resume formats/i)
    fireEvent.change(searchInput, { target: { value: 'Hipster' } })

    const previewButtons = await screen.findAllByRole('button', { name: /^preview$/i })
    fireEvent.click(previewButtons[previewButtons.length - 1])

    expect(await screen.findByText(/Author: Sarah Lang/i)).toBeTruthy()

    // Confirm selection from preview pane
    fireEvent.click(screen.getByRole('button', { name: /use this format/i }))
    expect(screen.getByTestId('selected-key').textContent).toBe('ol-cnpkkjdkyhhw')
  })

  it('resolves direct CDN URLs without proxying and shows View PDF Preview fallback button on image error', async () => {
    expect(
      templatesApi.getPreviewImageUrl({
        key: 'ol-cnpkkjdkyhhw',
        thumbnail_url: 'https://cdn.example.com/previews/ol-cnpkkjdkyhhw.webp',
      })
    ).toBe('https://cdn.example.com/previews/ol-cnpkkjdkyhhw.webp')

    expect(
      templatesApi.getPreviewImageUrl({
        key: 'ol-cnpkkjdkyhhw',
        thumbnail_url: '/api/v1/templates/ol-cnpkkjdkyhhw/thumbnail',
      })
    ).toBe('/api/v1/templates/ol-cnpkkjdkyhhw/thumbnail')

    vi.spyOn(templatesApi, 'list').mockResolvedValue({
      data: {
        built_in: [],
        overleaf: [
          {
            key: 'ol-cnpkkjdkyhhw',
            label: 'Simple Hipster CV',
            name: 'Simple Hipster CV',
            tag: 'Top Pick',
            description: 'Modern CV with sidebar',
            source: 'overleaf',
            page: 1,
            documentclass: 'simplehipstercv',
            thumbnail_url: '/api/v1/templates/ol-cnpkkjdkyhhw/thumbnail',
          },
        ],
        total: 1,
      },
    } as any)

    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: /browse all/i }))
    expect(await screen.findByRole('dialog', { name: /resume format gallery and preview/i })).toBeTruthy()

    const previewButtons = await screen.findAllByRole('button', { name: /^preview$/i })
    fireEvent.click(previewButtons[previewButtons.length - 1])

    const imgs = await screen.findAllByAltText('Simple Hipster CV preview')
    // Trigger error on the focused preview image (last match)
    fireEvent.error(imgs[imgs.length - 1])

    const pdfFallbackBtn = await screen.findByRole('button', { name: /preview unavailable/i })
    fireEvent.click(pdfFallbackBtn)

    expect(await screen.findByTitle('Simple Hipster CV PDF preview')).toBeTruthy()
  })
})
