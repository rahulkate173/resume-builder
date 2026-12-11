import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowDown,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCircle2,
  FileText,
  Github,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import ResumeLabStage from '@/components/landing/ResumeLabStage'
import { applyDocumentTheme, readStoredDarkTheme } from '@/utils/theme'

type BackendStatus = 'checking' | 'online' | 'offline'

const FEATURES = [
  {
    number: '01 / PROFILE & GITHUB',
    icon: FileText,
    title: 'Grounded in real work',
    desc: 'Import an old PDF resume or connect GitHub OAuth to surface verified projects without inventing claims.',
    link: 'Build your profile',
  },
  {
    number: '02 / MULTI-AGENT TAILORING',
    icon: Sparkles,
    title: 'Research + semantic ranking',
    desc: 'Tavily gathers company context while Supermemory ranks your synced repositories for each job description.',
    link: 'Explore AI tools',
  },
  {
    number: '03 / VERIFY & EXPORT',
    icon: CheckCircle2,
    title: 'ATS audited, LaTeX clean',
    desc: 'Every draft compiles to PDF and passes ATS + JD similarity checks before it lands on your dashboard.',
    link: 'Create your account',
  },
]

const TEMPLATES = [
  { name: 'Executive Monochrome', tag: 'ATS READY', desc: 'Single-column engineering & corporate' },
  { name: 'Modern Tech Minimal', tag: 'TECH', desc: 'Startups & product engineering' },
  { name: 'Classic Serif Academic', tag: 'CLASSIC', desc: 'Research, ML & quantitative roles' },
  { name: 'Compact Two-Column', tag: 'COMPACT', desc: 'Dense layout for senior profiles' },
]

function PixelResumeMark() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="4" y="2" width="12" height="4" fill="currentColor" />
      <rect x="3" y="6" width="14" height="2" fill="#2563eb" />
      <rect x="4" y="8" width="16" height="14" rx="1.5" fill="currentColor" fillOpacity="0.08" stroke="currentColor" strokeWidth="1.6" />
      <rect x="7" y="11" width="10" height="2" rx="0.5" fill="#2563eb" />
      <rect x="7" y="15" width="8" height="1.8" rx="0.5" fill="currentColor" fillOpacity="0.65" />
      <rect x="7" y="18.2" width="6" height="1.8" rx="0.5" fill="currentColor" fillOpacity="0.45" />
    </svg>
  )
}

function ContrastIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="7.2" stroke="currentColor" strokeWidth="1.6" />
      <path d="M10 2.8A7.2 7.2 0 0 1 10 17.2V2.8Z" fill="currentColor" />
    </svg>
  )
}

export default function Landing({ backendStatus: _backendStatus }: { backendStatus?: BackendStatus }) {
  const [isDark, setIsDark] = useState<boolean>(readStoredDarkTheme)

  const toggleTheme = () => {
    setIsDark((current) => {
      const next = !current
      window.localStorage.setItem('app-theme', next ? 'dark' : 'light')
      applyDocumentTheme(next)
      return next
    })
  }

  return (
    <main className={`landing-page${isDark ? ' theme-dark' : ''}`}>
      <div className="landing-frame">
        <header className="landing-nav">
          <Link to="/" className="landing-brand" aria-label="buildCV home">
            <span className="landing-brand-mark"><PixelResumeMark /></span>
            <span className="landing-wordmark">buildCV</span>
          </Link>

          <div className="landing-nav-actions">
            <button
              type="button"
              className="landing-header-control w-9"
              onClick={toggleTheme}
              aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
              title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
            >
              <ContrastIcon />
            </button>
            <a
              className="landing-header-control px-3 gap-2"
              href="https://github.com/rahulkate173/resume-builder"
              target="_blank"
              rel="noreferrer"
              aria-label="Open ResumeBuilder on GitHub"
              title="Open ResumeBuilder on GitHub"
            >
              <Github aria-hidden="true" />
              <span className="hidden sm:inline font-mono text-xs">GitHub</span>
            </a>
            <Link to="/login" className="landing-button primary landing-nav-cta">
              Open lab <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
            </Link>
          </div>
        </header>

        <section className="landing-hero">
          <div className="hero-layout">
            <div className="hero-content">
              <span className="landing-kicker">
                MULTI-AGENT RESUME LAB · OPEN SOURCE
              </span>
              <h1>
                Make your experience<br />
                <span>impossible to miss.</span>
              </h1>
              <p className="hero-description">
                Inspect how every resume is built: research the company, rank your most relevant
                GitHub projects, verify ATS readiness, and export crisp LaTeX PDFs.
              </p>
              <div className="landing-actions">
                <Link to="/register" id="cta-get-started" className="landing-button primary">
                  Build my resume <ArrowRight aria-hidden="true" />
                </Link>
                <a href="#how-it-works" className="landing-button">
                  See the pipeline <ArrowDown aria-hidden="true" />
                </a>
              </div>
              <div className="hero-badges">
                <span><Check aria-hidden="true" /> Free to start</span>
                <span><Check aria-hidden="true" /> BYOK or offline fallback</span>
                <span><Check aria-hidden="true" /> LaTeX → PDF</span>
              </div>
            </div>

            <ResumeLabStage />
          </div>
        </section>

        <section className="landing-section" id="how-it-works">
          <div className="section-heading">
            <span className="landing-kicker">THREE CLEAR STAGES</span>
            <h2>From raw profile to verified PDF.</h2>
            <p>
              No black-box rewriting. Review company research, choose your GitHub projects,
              and watch each agent stage execute in real time.
            </p>
          </div>

          <div className="landing-features">
            {FEATURES.map(({ number, icon: Icon, title, desc, link }) => (
              <article key={title}>
                <span className="landing-kicker">{number}</span>
                <h3>
                  <span className="inline-flex items-center gap-2">
                    <Icon className="w-4 h-4 text-[var(--landing-accent)]" aria-hidden="true" />
                    {title}
                  </span>
                </h3>
                <p>{desc}</p>
                <Link to="/register">{link} <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" /></Link>
              </article>
            ))}
          </div>

          <div className="landing-capability-list" aria-label="Resume builder capabilities">
            {[
              'Multi-Agent AI Pipeline',
              'JD Gap Analysis',
              'ATS Score Auditor',
              'GitHub OAuth + Supermemory',
              'LaTeX → PDF Export',
            ].map((capability) => (
              <span key={capability}><Check aria-hidden="true" /> {capability}</span>
            ))}
          </div>
        </section>

        <section className="landing-section local-section" id="features">
          <div>
            <span className="landing-kicker">TEMPLATES &amp; CONTROL</span>
            <h2>Clarity you can stand behind.</h2>
            <p className="text-sm text-[var(--landing-text)] leading-relaxed mb-5">
              Every template compiles into clean, ATS-readable LaTeX. Switch layouts anytime without
              re-entering your work history or losing verified bullets.
            </p>
            <div className="space-y-2.5 mb-6">
              {[
                'Suggestions grounded strictly in your saved profile & repos',
                'Optional company website URL for focused Tavily research',
                'Encrypted BYOK keys for Gemini, Groq, and Supermemory',
              ].map((point) => (
                <div key={point} className="flex items-center gap-2 text-xs text-[var(--landing-text)]">
                  <CheckCircle2 className="w-3.5 h-3.5 flex-shrink-0 text-[var(--landing-accent)]" aria-hidden="true" />
                  <span>{point}</span>
                </div>
              ))}
            </div>
            <Link to="/register" className="landing-button primary">
              Open workspace <ArrowRight aria-hidden="true" />
            </Link>
          </div>

          <div className="landing-terminal">
            <div className="terminal-heading">
              <span>ATS TEMPLATES (04)</span>
              <span>SINGLE-PAGE VERIFIED</span>
            </div>
            <div className="divide-y divide-[var(--landing-line-soft)]">
              {TEMPLATES.map(({ name, tag, desc }, index) => (
                <div key={name} className="flex items-center justify-between gap-3 px-4 py-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <span className="font-mono text-[11px] text-[var(--landing-subtle)]">
                      0{index + 1}
                    </span>
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-[var(--landing-brand)] truncate">
                        {name}
                      </div>
                      <div className="text-xs text-[var(--landing-text)] truncate">{desc}</div>
                    </div>
                  </div>
                  <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-[var(--landing-lab-sky)] border border-[var(--landing-lab-border)] text-[var(--landing-accent)] flex-shrink-0">
                    {tag}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="landing-section" id="promise">
          <div className="flex flex-wrap items-center justify-between gap-6">
            <div className="max-w-xl">
              <span className="landing-kicker">
                <ShieldCheck className="w-3.5 h-3.5 text-[var(--landing-accent)]" aria-hidden="true" />
                PRIVACY &amp; BYOK FIRST
              </span>
              <h2>Your credentials and private repos stay yours.</h2>
              <p className="text-sm text-[var(--landing-text)] leading-relaxed m-0">
                API keys and GitHub OAuth tokens are encrypted at rest, never exposed in resumes or logs,
                and wiped immediately on disconnect.
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <Link to="/login" className="landing-button">Sign in</Link>
              <Link to="/register" className="landing-button primary">
                Start building <ArrowRight aria-hidden="true" />
              </Link>
            </div>
          </div>
        </section>

        <footer className="landing-footer">
          <span>buildCV · Open-source multi-agent resume lab</span>
          <div className="flex items-center gap-4">
            <a href="https://github.com/rahulkate173/resume-builder" target="_blank" rel="noreferrer">
              GitHub
            </a>
            <Link to="/login">Sign in</Link>
            <Link to="/register">Register</Link>
          </div>
        </footer>
      </div>
    </main>
  )
}
