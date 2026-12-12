import { useState } from 'react'
import { ArrowRight, Check, FileUp, Github, Menu, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import PixelDocumentMark from '@/components/landing/PixelDocumentMark'

type StudioTemplateKey = 'swe' | 'ml' | 'fullstack'

const STUDIO_TEMPLATES: Record<
  StudioTemplateKey,
  {
    pill: string
    templateName: string
    atsScore: string
    jdMatch: string
    roleHeader: string
    bullet: string
    texSnippet: string
  }
> = {
  swe: {
    pill: 'SWE / Systems',
    templateName: 'Executive Monochrome',
    atsScore: '97/100 ATS',
    jdMatch: '94% JD Match',
    roleHeader: 'Backend & Distributed Systems · Single-Page LaTeX',
    bullet: 'Reduced API p99 latency by 44% across async Python services handling 14k req/min.',
    texSnippet: '\\resumeItem{Reduced API p99 latency by 44\\% across async Python services.}',
  },
  ml: {
    pill: 'AI / ML Research',
    templateName: 'Classic Serif Academic',
    atsScore: '98/100 ATS',
    jdMatch: '96% JD Match',
    roleHeader: 'Applied ML & LLM Systems · Papers + Open-Source',
    bullet: 'Built 7-agent LangGraph tailoring pipeline with deterministic ATS verification loops.',
    texSnippet: '\\resumeItem{Built 7-agent LangGraph pipeline with deterministic ATS checks.}',
  },
  fullstack: {
    pill: 'Full-Stack',
    templateName: 'Modern Tech Minimal',
    atsScore: '95/100 ATS',
    jdMatch: '92% JD Match',
    roleHeader: 'Product & Platform Engineering · TypeScript + FastAPI',
    bullet: 'Shipped SSE-streamed LaTeX editor and GitHub OAuth repo sync with Fernet encryption.',
    texSnippet: '\\resumeItem{Shipped SSE-streamed LaTeX editor and GitHub OAuth repo sync.}',
  },
}

export default function InsideStudioPreview() {
  const [selectedTemplate, setSelectedTemplate] = useState<StudioTemplateKey>('swe')
  const [menuOpen, setMenuOpen] = useState(false)

  const active = STUDIO_TEMPLATES[selectedTemplate]

  return (
    <section className="landing-section" id="inside-studio">
      <div className="mb-8">
        <span className="landing-kicker">Interactive preview</span>
        <h2>Inside the studio</h2>
      </div>

      <div className="studio-dotted-frame">
        <div className="studio-window">
          {/* Embedded Studio Top Bar */}
          <div className="flex items-center justify-between px-4 sm:px-5 h-12 border-b border-[var(--landing-line)] bg-[var(--landing-surface)]">
            <div className="flex items-center gap-2 text-[var(--landing-brand)]">
              <PixelDocumentMark className="w-4 h-4" />
              <span className="font-mono text-xs font-semibold">buildCV</span>
            </div>

            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-expanded={menuOpen}
              aria-label="Toggle studio menu"
              className="inline-flex items-center justify-center w-8 h-8 rounded-md border border-[var(--landing-line)] bg-[var(--landing-paper)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
            >
              {menuOpen ? <X className="w-4 h-4" /> : <Menu className="w-4 h-4" />}
            </button>
          </div>

          {menuOpen && (
            <div className="flex flex-wrap items-center gap-2 px-5 py-2.5 border-b border-[var(--landing-line)] bg-[var(--landing-lab-sky)] text-xs font-mono">
              <Link to="/editor/new" className="px-2.5 py-1 rounded bg-[var(--landing-paper)] border border-[var(--landing-line)] text-[var(--landing-brand)] hover:border-[var(--landing-accent)]">
                LaTeX Editor
              </Link>
              <Link to="/jd-resume" className="px-2.5 py-1 rounded bg-[var(--landing-paper)] border border-[var(--landing-line)] text-[var(--landing-brand)] hover:border-[var(--landing-accent)]">
                JD Tailoring
              </Link>
              <Link to="/upload-resume" className="px-2.5 py-1 rounded bg-[var(--landing-paper)] border border-[var(--landing-line)] text-[var(--landing-brand)] hover:border-[var(--landing-accent)]">
                PDF Import
              </Link>
              <Link to="/profile" className="px-2.5 py-1 rounded bg-[var(--landing-paper)] border border-[var(--landing-line)] text-[var(--landing-brand)] hover:border-[var(--landing-accent)]">
                GitHub Sync
              </Link>
            </div>
          )}

          {/* Embedded Studio Body */}
          <div className="p-5 sm:p-8 space-y-6">
            <div className="max-w-2xl space-y-3">
              <div className="font-mono text-xs font-semibold text-[var(--landing-accent)]">
                buildCV
              </div>
              <p className="text-sm sm:text-base text-[var(--landing-text)] leading-relaxed m-0">
                Understand how your resume scores. Sync repositories as you ship, explore ATS
                templates, or tailor your CV for a specific role.
              </p>

              <div className="flex flex-wrap items-center gap-2.5 pt-1">
                <Link to="/register" className="landing-button primary text-xs sm:text-sm min-h-[38px] py-2 px-4">
                  Start a resume
                </Link>
                <Link to="/upload-resume" className="landing-button text-xs sm:text-sm min-h-[38px] py-2 px-4">
                  Import existing PDF
                </Link>
              </div>
            </div>

            {/* Workspace OAuth Note */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--landing-line)] bg-[var(--landing-surface)] px-4 py-3">
              <p className="text-xs sm:text-[13px] text-[var(--landing-text)] m-0">
                Connect GitHub OAuth to auto-sync your repos with semantic caching. You can edit
                LaTeX templates without logging in.
              </p>
              <Link
                to="/profile"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-[var(--landing-control)] bg-[var(--landing-paper)] text-xs font-semibold text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors flex-shrink-0"
              >
                <Github className="w-3.5 h-3.5" aria-hidden="true" />
                Connect GitHub
              </Link>
            </div>

            {/* Interactive Template Pills + Live Output */}
            <div className="grid grid-cols-1 lg:grid-cols-[1fr_1.15fr] gap-6 pt-1">
              <div className="space-y-5">
                <div>
                  <div className="text-[11px] font-mono uppercase tracking-wider text-[var(--landing-muted)] mb-2.5">
                    Explore a template
                  </div>
                  <div className="flex flex-wrap gap-2" role="tablist" aria-label="Explore a template">
                    {(Object.keys(STUDIO_TEMPLATES) as StudioTemplateKey[]).map((key) => {
                      const isActive = selectedTemplate === key
                      return (
                        <button
                          key={key}
                          type="button"
                          role="tab"
                          aria-selected={isActive}
                          onClick={() => setSelectedTemplate(key)}
                          className={`px-3 py-1.5 rounded-md text-xs font-medium border transition-colors ${
                            isActive
                              ? 'bg-[var(--landing-accent)] text-white border-[var(--landing-accent)] shadow-sm'
                              : 'bg-[var(--landing-surface)] text-[var(--landing-ink)] border-[var(--landing-control)] hover:bg-[var(--landing-hover)]'
                          }`}
                        >
                          {STUDIO_TEMPLATES[key].pill}
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div>
                  <div className="text-[11px] font-mono uppercase tracking-wider text-[var(--landing-muted)] mb-2.5">
                    Use your own data
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Link
                      to="/profile"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-[var(--landing-control)] bg-[var(--landing-paper)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
                    >
                      <Github className="w-3.5 h-3.5" aria-hidden="true" />
                      Import from GitHub
                    </Link>
                    <Link
                      to="/upload-resume"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-[var(--landing-control)] bg-[var(--landing-paper)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
                    >
                      <FileUp className="w-3.5 h-3.5" aria-hidden="true" />
                      Upload PDF / JSON
                    </Link>
                  </div>
                </div>
              </div>

              {/* Selected Template Live Card */}
              <div
                role="tabpanel"
                className="rounded-lg border border-[var(--landing-line)] bg-[var(--landing-surface)] p-4 space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-[var(--landing-line)]">
                  <div>
                    <div className="text-sm font-semibold text-[var(--landing-brand)]">
                      {active.templateName}
                    </div>
                    <div className="text-[11px] font-mono text-[var(--landing-muted)]">
                      {active.roleHeader}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-[var(--landing-lab-sky)] border border-[var(--landing-lab-border)] text-[var(--landing-accent)]">
                      {active.atsScore}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-emerald-500/10 border border-emerald-500/25 text-emerald-600 dark:text-emerald-400">
                      {active.jdMatch}
                    </span>
                  </div>
                </div>

                <div className="flex items-start gap-2 text-xs text-[var(--landing-strong)]">
                  <Check className="w-3.5 h-3.5 mt-0.5 flex-shrink-0 text-[var(--landing-accent)]" aria-hidden="true" />
                  <span>{active.bullet}</span>
                </div>

                <pre className="rounded border border-[var(--landing-line)] bg-[var(--landing-paper)] px-3 py-2 font-mono text-[11px] text-[var(--landing-text)] overflow-x-auto">
                  {active.texSnippet}
                </pre>

                <div className="flex justify-end">
                  <Link
                    to="/login"
                    className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--landing-accent)] hover:underline underline-offset-4"
                  >
                    Open template in studio <ArrowRight className="w-3 h-3" aria-hidden="true" />
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  )
}
