import { Moon, Sun } from 'lucide-react'
import { Link } from 'react-router-dom'

interface LandingFooterProps {
  isDark: boolean
  onToggleTheme: () => void
}

export default function LandingFooter({ isDark, onToggleTheme }: LandingFooterProps) {
  return (
    <footer className="landing-footer">
      <div className="grid grid-cols-1 md:grid-cols-[1.3fr_1fr_1fr_1fr] gap-8 pb-10 border-b border-[var(--landing-line)]">
        <div className="space-y-1.5">
          <div className="text-sm font-semibold text-[var(--landing-brand)]">
            Stay sharp. Ship your story.
          </div>
          <p className="text-xs text-[var(--landing-text)] m-0">
            A small studio for high-signal resumes.
          </p>
        </div>

        <div className="space-y-2.5">
          <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-[var(--landing-brand)]">
            Explore
          </div>
          <ul className="space-y-1.5 text-xs text-[var(--landing-text)]">
            <li><Link to="/login">Studio</Link></li>
            <li><a href="#inside-studio">Templates</a></li>
            <li><Link to="/jd-resume">ATS Checker</Link></li>
            <li><a href="#features-breakdown">Compare</a></li>
          </ul>
        </div>

        <div className="space-y-2.5">
          <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-[var(--landing-brand)]">
            Build
          </div>
          <ul className="space-y-1.5 text-xs text-[var(--landing-text)]">
            <li><Link to="/profile">GitHub Sync</Link></li>
            <li><Link to="/editor/new">LaTeX Engine</Link></li>
            <li>
              <a
                href="https://github.com/rahulkate173/resume-builder/blob/main/README.md"
                target="_blank"
                rel="noreferrer"
              >
                Docs
              </a>
            </li>
            <li>
              <a
                href="https://github.com/rahulkate173/resume-builder"
                target="_blank"
                rel="noreferrer"
              >
                GitHub
              </a>
            </li>
          </ul>
        </div>

        <div className="space-y-2.5">
          <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-[var(--landing-brand)]">
            Legal
          </div>
          <ul className="space-y-1.5 text-xs text-[var(--landing-text)]">
            <li>
              <a
                href="https://github.com/rahulkate173/resume-builder/blob/main/LICENSE"
                target="_blank"
                rel="noreferrer"
              >
                Terms of use
              </a>
            </li>
            <li>
              <a
                href="https://github.com/rahulkate173/resume-builder/blob/main/docs/GITHUB_OAUTH.md"
                target="_blank"
                rel="noreferrer"
              >
                Privacy policy
              </a>
            </li>
          </ul>
        </div>
      </div>

      <div className="pt-6 flex flex-wrap items-center justify-between gap-4 text-xs">
        <span className="font-mono font-semibold tracking-wider text-[var(--landing-brand)]">
          b u i l d C V
        </span>

        <span className="text-[var(--landing-subtle)]">
          Curated by Rahul Kate © 2026 All Rights Reserved
        </span>

        <button
          type="button"
          onClick={onToggleTheme}
          aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
          title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border border-[var(--landing-line)] bg-[var(--landing-surface)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
        >
          {isDark ? <Sun className="w-3.5 h-3.5" aria-hidden="true" /> : <Moon className="w-3.5 h-3.5" aria-hidden="true" />}
          <span className="font-mono text-[11px]">{isDark ? 'Light' : 'Dark'}</span>
        </button>
      </div>
    </footer>
  )
}
