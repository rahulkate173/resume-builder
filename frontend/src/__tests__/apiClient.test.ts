import { describe, expect, it, vi } from 'vitest'

const { postMock } = vi.hoisted(() => ({
  postMock: vi.fn().mockResolvedValue({ data: {} }),
}))

vi.mock('axios', () => ({
  default: {
    create: vi.fn(() => ({
      post: postMock,
      get: vi.fn(),
      put: vi.fn(),
      patch: vi.fn(),
      delete: vi.fn(),
      interceptors: {
        request: { use: vi.fn() },
        response: { use: vi.fn() },
      },
    })),
  },
}))

import { profileApi } from '@/api/client'

describe('profileApi.parseResume query string', () => {
  it('formats query parameters cleanly for every (apply, useGroq) combination', async () => {
    const file = new File(['resume'], 'resume.pdf', { type: 'application/pdf' })

    await profileApi.parseResume(file, false, false)
    expect(postMock).toHaveBeenLastCalledWith(
      '/profiles/parse-resume',
      expect.any(FormData),
      expect.any(Object)
    )

    await profileApi.parseResume(file, false, true)
    expect(postMock).toHaveBeenLastCalledWith(
      '/profiles/parse-resume?use_groq=true',
      expect.any(FormData),
      expect.any(Object)
    )

    await profileApi.parseResume(file, true, false)
    expect(postMock).toHaveBeenLastCalledWith(
      '/profiles/parse-resume?apply=true',
      expect.any(FormData),
      expect.any(Object)
    )

    await profileApi.parseResume(file, true, true)
    expect(postMock).toHaveBeenLastCalledWith(
      '/profiles/parse-resume?apply=true&use_groq=true',
      expect.any(FormData),
      expect.any(Object)
    )
  })
})
