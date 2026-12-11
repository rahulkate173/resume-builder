import React from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, CheckCircle2, ShieldCheck } from 'lucide-react'
import { useAppTheme } from '@/utils/theme'

type BackendStatus = 'checking' | 'online' | 'offline'

interface AuthShellProps {
  title: string
  subtitle: string
  kicker: string
  backendStatus?: BackendStatus
  children: React.ReactNode
  footer: React.ReactNode
}

export default function AuthShell({
  title,
  subtitle,
  kicker,
  backendStatus: _backendStatus,
  children,
  footer,
}: AuthShellProps) {
  const { isDark, toggleTheme } = useAppTheme()

  return (
    <div className="min-h-screen bg-[var(--gf-paper)] text-[var(--gf-ink)] px-4 sm:px-8">
      <div className="max-w-5xl mx-auto border-x border-[var(--gf-line)] min-h-screen flex flex-col">
        {/* Top bar */}
        <header className="h-[68px] px-6 sm:px-9 border-b border-[var(--gf-line)] flex items-center justify-between gap-4">
          <Link
            to="/"
            className="inline-flex items-center gap-2.5 text-[17px] font-medium tracking-tight text-[var(--gf-brand)]"
          >
            <svg viewBox="0 0 24 24" fill="none" className="w-5 h-5" aria-hidden="true">
              <rect x="4" y="2" width="12" height="4" fill="currentColor" />
              <rect x="3" y="6" width="14" height="2" fill="#2563eb" />
              <rect x="4" y="8" width="16" height="14" rx="1.5" fill="currentColor" fillOpacity="0.08" stroke="currentColor" strokeWidth="1.6" />
              <rect x="7" y="11" width="10" height="2" rx="0.5" fill="#2563eb" />
              <rect x="7" y="15" width="8" height="1.8" rx="0.5" fill="currentColor" fillOpacity="0.65" />
            </svg>
            <span className="tracking-tight">buildCV</span>
          </Link>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={toggleTheme}
              className="w-9 h-9 rounded-[10px] border border-[var(--gf-line)] bg-[var(--gf-paper)] text-[var(--gf-brand)] hover:bg-[var(--gf-hover)] inline-flex items-center justify-center transition-colors"
              aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
              title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
            >
              <svg viewBox="0 0 20 20" fill="none" className="w-4 h-4" aria-hidden="true">
                <circle cx="10" cy="10" r="7.2" stroke="currentColor" strokeWidth="1.6" />
                <path d="M10 2.8A7.2 7.2 0 0 1 10 17.2V2.8Z" fill="currentColor" />
              </svg>
            </button>
            <Link
              to="/"
              className="h-9 px-3 rounded-[10px] border border-[var(--gf-line)] bg-[var(--gf-paper)] text-[var(--gf-brand)] hover:bg-[var(--gf-hover)] inline-flex items-center gap-1.5 text-xs font-medium transition-colors"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Home
            </Link>
          </div>
        </header>

        {/* Split body */}
        <div className="flex-1 grid grid-cols-1 lg:grid-cols-[1fr_400px] items-center gap-10 px-6 sm:px-10 py-10">
          {/* Left editorial specs */}
          <aside className="hidden lg:block space-y-6 pr-6">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--gf-muted)]">
              {kicker}
            </span>
            <h2 className="text-3xl font-bold tracking-tight text-[var(--gf-brand)] leading-tight">
              Inspectable AI resume workflows built for real engineering work.
            </h2>
            <p className="text-sm text-[var(--gf-text)] leading-relaxed max-w-md">
              Connect your profile, optionally authorize private GitHub repositories, and export
              ATS-verified LaTeX PDFs from one calm workspace.
            </p>

            <div className="border-t border-[var(--gf-line)] pt-5 space-y-3 max-w-md">
              {[
                '7-stage LangGraph pipeline with live step trace & HITL review',
                'Minimum OAuth identity scopes unless you authorize private repos',
                'Encrypted per-user BYOK secrets with deterministic offline fallback',
              ].map((item) => (
                <div key={item} className="flex items-start gap-2.5 text-xs text-[var(--gf-text)]">
                  <CheckCircle2 className="w-4 h-4 flex-shrink-0 mt-0.5 text-[var(--gf-accent)]" />
                  <span>{item}</span>
                </div>
              ))}
            </div>

            <div className="inline-flex items-center gap-2 px-3 py-2 rounded-md border border-[var(--gf-line)] bg-[var(--gf-surface)] text-[11px] font-mono text-[var(--gf-muted)]">
              <ShieldCheck className="w-3.5 h-3.5 text-[var(--gf-accent)]" />
              No credentials exposed in resumes or client storage
            </div>
          </aside>

          {/* Right auth card */}
          <div className="w-full max-w-sm mx-auto lg:mx-0">
            <div className="mb-6">
              <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--gf-accent)]">
                ACCOUNT ACCESS
              </span>
              <h1 className="text-2xl font-bold tracking-tight text-[var(--gf-brand)] mt-1">
                {title}
              </h1>
              <p className="text-sm text-[var(--gf-text)] mt-1">{subtitle}</p>
            </div>

            {children}

            <div className="text-center text-sm text-[var(--gf-text)] mt-5">
              {footer}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
