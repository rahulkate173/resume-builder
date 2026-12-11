import { useLayoutEffect, useState } from 'react'

export const THEME_STORAGE_KEY = 'app-theme'

export function readStoredDarkTheme(): boolean {
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) === 'dark'
  } catch {
    return false
  }
}

export function applyDocumentTheme(isDark: boolean): void {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('light', !isDark)
  document.documentElement.classList.toggle('dark', isDark)
}

export function useAppTheme() {
  const [isDark, setIsDark] = useState<boolean>(readStoredDarkTheme)

  useLayoutEffect(() => {
    applyDocumentTheme(isDark)
  }, [isDark])

  const toggleTheme = () => {
    setIsDark((current) => {
      const next = !current
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next ? 'dark' : 'light')
      } catch {
        // Ignore storage errors in restricted contexts
      }
      applyDocumentTheme(next)
      return next
    })
  }

  return { isDark, toggleTheme }
}
