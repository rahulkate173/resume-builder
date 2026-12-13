import { useState } from 'react'
import { ArrowRight, Terminal } from 'lucide-react'
import { Link } from 'react-router-dom'
import AsciiResumeArt from '@/components/landing/AsciiResumeArt'
import DeveloperWorkflowSection from '@/components/landing/DeveloperWorkflowSection'
import FeatureBreakdownSection from '@/components/landing/FeatureBreakdownSection'
import GuidesAndTemplatesSection from '@/components/landing/GuidesAndTemplatesSection'
import InsideStudioPreview from '@/components/landing/InsideStudioPreview'
import LandingFooter from '@/components/landing/LandingFooter'
import LandingNavbar from '@/components/landing/LandingNavbar'
import { applyDocumentTheme, readStoredDarkTheme } from '@/utils/theme'

type BackendStatus = 'checking' | 'online' | 'offline'

export default function Landing({ backendStatus }: { backendStatus?: BackendStatus }) {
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
        <LandingNavbar isDark={isDark} onToggleTheme={toggleTheme} />

        {/* Hero Section */}
        <section className="landing-hero">
          <div className="hero-layout">
            <div className="hero-content">
              <span className="landing-kicker">
                Multi-agent tailoring and LaTeX compilation
              </span>

              <h1>
                AI <span className="hero-pixel-highlight">resumes</span>.
                <br />
                Made <span className="hero-pixel-highlight">verifiable</span>.
              </h1>

              <p className="hero-description">
                Which projects actually match the job description? Sync your GitHub repos, pick an
                ATS-tested template, and inspect the compiled LaTeX PDF behind it. You can also
                import an existing resume to tailor.
              </p>

              <div className="landing-actions">
                <Link to="/login" id="cta-get-started" className="landing-button primary">
                  Open studio <ArrowRight aria-hidden="true" />
                </Link>
                <Link to="/profile" className="landing-button">
                  <Terminal className="w-4 h-4 text-[var(--landing-muted)]" aria-hidden="true" />
                  Sync GitHub
                </Link>
              </div>
            </div>

            <AsciiResumeArt backendStatus={backendStatus} />
          </div>
        </section>

        <InsideStudioPreview />

        <FeatureBreakdownSection />

        <GuidesAndTemplatesSection />

        <DeveloperWorkflowSection />

        <LandingFooter isDark={isDark} onToggleTheme={toggleTheme} />
      </div>
    </main>
  )
}
