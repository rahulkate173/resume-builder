import { useState } from 'react'
import { Check, CheckCircle2, Copy } from 'lucide-react'

type WorkflowTab = 'studio' | 'oauth' | 'api'

const WORKFLOW_TABS: Record<
  WorkflowTab,
  {
    label: string
    step1Title: string
    step1Code: string
    step2Title: string
    step2Code: string
  }
> = {
  studio: {
    label: 'Web Studio',
    step1Title: '1. Launch local dev or open the hosted studio',
    step1Code: `# Start FastAPI backend + React studio locally
docker compose up --build
# Studio ready at http://localhost:3000`,
    step2Title: '2. Generate a JD-tailored LaTeX resume',
    step2Code: `# Select JD + target role in BuildCV Studio
buildcv tailor --role "Backend Engineer" --template executive --compile pdf`,
  },
  oauth: {
    label: 'GitHub OAuth',
    step1Title: '1. Authorize minimum-scope GitHub login or private repo sync',
    step1Code: `# Login uses read-only identity scopes (read:user, user:email)
POST /api/v1/auth/github/start
{"redirect_uri": "https://resume-builder-rho-sooty.vercel.app/auth/github/callback"}`,
    step2Title: '2. Select authorized repos & rank against the job description',
    step2Code: `# Cache repo metadata in Supermemory & pick Top-4 projects
PUT /api/v1/github/oauth/selected-repos
{"repositories": [{"full_name": "you/distributed-cache", "private": true}]}`,
  },
  api: {
    label: 'API',
    step1Title: '1. Prepare company intel & ranked GitHub projects (HITL)',
    step1Code: `curl -X POST https://api.buildcv.app/api/v1/jd-resume/prepare \\
  -H "Authorization: Bearer $BUILD_CV_TOKEN" \\
  -d '{"company":"Acme","job_role":"ML Engineer","job_description":"..."}'`,
    step2Title: '2. Stream SSE generation, ATS verification, and LaTeX PDF export',
    step2Code: `curl -N -X POST https://api.buildcv.app/api/v1/jd-resume/generate \\
  -H "Authorization: Bearer $BUILD_CV_TOKEN" \\
  -d '{"template":"executive","selected_repos":["you/ml-pipeline"]}'`,
  },
}

export default function DeveloperWorkflowSection() {
  const [activeTab, setActiveTab] = useState<WorkflowTab>('studio')
  const [copiedStep, setCopiedStep] = useState<'step1' | 'step2' | null>(null)

  const current = WORKFLOW_TABS[activeTab]

  const handleCopy = async (step: 'step1' | 'step2', code: string) => {
    try {
      await navigator.clipboard?.writeText(code)
      setCopiedStep(step)
      window.setTimeout(() => setCopiedStep((prev) => (prev === step ? null : prev)), 1800)
    } catch {
      // Clipboard may be unavailable in non-HTTPS contexts
    }
  }

  return (
    <section className="landing-section bg-[var(--landing-surface)]" id="workflow">
      <div className="max-w-2xl mb-8">
        <span className="landing-kicker">Developer workflow</span>
        <h2>Sync your GitHub, compile LaTeX in seconds.</h2>
      </div>

      {/* Mode Tabs */}
      <div className="inline-flex rounded-lg border border-[var(--landing-line)] bg-[var(--landing-paper)] p-1 mb-6" role="tablist" aria-label="Workflow mode">
        {(Object.keys(WORKFLOW_TABS) as WorkflowTab[]).map((key) => {
          const selected = activeTab === key
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => {
                setActiveTab(key)
                setCopiedStep(null)
              }}
              className={`px-3.5 py-1.5 rounded-md text-xs font-mono font-medium transition-colors ${
                selected
                  ? 'bg-[var(--landing-accent)] text-white'
                  : 'text-[var(--landing-text)] hover:text-[var(--landing-brand)]'
              }`}
            >
              {WORKFLOW_TABS[key].label}
            </button>
          )
        })}
      </div>

      {/* Two numbered steps */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5" role="tabpanel">
        {[
          { key: 'step1' as const, num: '1', title: current.step1Title, code: current.step1Code },
          { key: 'step2' as const, num: '2', title: current.step2Title, code: current.step2Code },
        ].map((step) => {
          const isCopied = copiedStep === step.key
          return (
            <div key={step.key} className="landing-terminal flex flex-col">
              <div className="terminal-heading">
                <span className="inline-flex items-center gap-2 font-sans text-xs font-semibold text-[var(--landing-brand)]">
                  <span className="inline-flex items-center justify-center w-5 h-5 rounded-full bg-[var(--landing-lab-sky)] border border-[var(--landing-lab-border)] font-mono text-[11px] text-[var(--landing-accent)]">
                    {step.num}
                  </span>
                  {step.title.replace(/^\d+\.\s*/, '')}
                </span>
                <button
                  type="button"
                  onClick={() => handleCopy(step.key, step.code)}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded border border-[var(--landing-line)] bg-[var(--landing-paper)] font-mono text-[10px] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
                >
                  {isCopied ? (
                    <>
                      <Check className="w-3 h-3 text-emerald-500" aria-hidden="true" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="w-3 h-3" aria-hidden="true" />
                      Copy
                    </>
                  )}
                </button>
              </div>
              <pre className="p-4 font-mono text-[11.5px] leading-relaxed text-[var(--landing-strong)] overflow-x-auto flex-1">
                {step.code}
              </pre>
            </div>
          )
        })}
      </div>

      {/* Realistic Trace Output Card */}
      <div className="mt-5 rounded-lg border border-[var(--landing-lab-border)] bg-[var(--landing-paper)] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 font-mono text-xs text-[var(--landing-brand)]">
          <CheckCircle2 className="w-4 h-4 text-emerald-500 flex-shrink-0" aria-hidden="true" />
          <span>
            buildcv compiled in 420 ms · LaTeX PDF ready · 98/100 ATS score · 0 overflow warnings
          </span>
        </div>
        <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-[var(--landing-lab-sky)] border border-[var(--landing-lab-border)] text-[var(--landing-accent)]">
          TRACE VERIFIED
        </span>
      </div>
    </section>
  )
}
