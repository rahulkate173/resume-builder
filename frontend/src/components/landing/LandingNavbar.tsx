import { useEffect, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import PixelDocumentMark from '@/components/landing/PixelDocumentMark'

interface LandingNavbarProps {
  isDark: boolean
  onToggleTheme: () => void
}

function ContrastHatchIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" className="w-4 h-4" aria-hidden="true">
      <defs>
        <clipPath id="gf-contrast-right-half">
          <rect x="10" y="2" width="8" height="16" />
        </clipPath>
      </defs>
      <circle cx="10" cy="10" r="6.8" stroke="currentColor" strokeWidth="1.5" />
      <line x1="10" y1="3.2" x2="10" y2="16.8" stroke="currentColor" strokeWidth="1.4" />
      <g clipPath="url(#gf-contrast-right-half)" stroke="currentColor" strokeWidth="1.3">
        <line x1="8" y1="7" x2="15" y2="0" />
        <line x1="8" y1="10.5" x2="17" y2="1.5" />
        <line x1="8" y1="14" x2="18" y2="4" />
        <line x1="8" y1="17.5" x2="18" y2="7.5" />
        <line x1="10" y1="19" x2="18" y2="11" />
      </g>
    </svg>
  )
}

function GitHubOctocatIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className="w-[18px] h-[18px]" aria-hidden="true">
      <path
        fillRule="evenodd"
        clipRule="evenodd"
        d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2Z"
      />
    </svg>
  )
}

export default function LandingNavbar({ isDark, onToggleTheme }: LandingNavbarProps) {
  const [stars, setStars] = useState<number | null>(null)

  useEffect(() => {
    if (import.meta.env.MODE === 'test') return
    let active = true
    fetch('https://api.github.com/repos/rahulkate173/resume-builder')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || typeof data.stargazers_count !== 'number') return
        setStars(data.stargazers_count)
      })
      .catch(() => {
        // Ignore network errors / rate limits gracefully
      })
    return () => {
      active = false
    }
  }, [])

  return (
    <header className="landing-nav">
      <Link to="/" className="landing-brand" aria-label="buildCV home">
        <span className="landing-brand-mark">
          <PixelDocumentMark />
        </span>
        <span className="landing-wordmark">buildCV</span>
      </Link>

      <div className="landing-nav-actions">
        <button
          type="button"
          className="landing-header-control w-9"
          onClick={onToggleTheme}
          aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
          title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
        >
          <ContrastHatchIcon />
        </button>

        <a
          className="landing-header-control px-3 gap-2"
          href="https://github.com/rahulkate173/resume-builder"
          target="_blank"
          rel="noreferrer"
          aria-label="Star BuildCV on GitHub"
          title="Star BuildCV on GitHub"
        >
          <GitHubOctocatIcon />
          {stars !== null && (
            <span className="text-[13px] font-medium tabular-nums text-[var(--landing-text)]">
              {stars}
            </span>
          )}
        </a>

        <Link to="/login" className="landing-button primary landing-nav-cta">
          Open studio <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
        </Link>
      </div>
    </header>
  )
}
