import { useState } from 'react'
import { Check, CheckCircle2, Code2, Cpu, FileText, GitBranch } from 'lucide-react'

type LabTab = 'resume' | 'trace' | 'latex'
type TemplateId = 'executive' | 'modern' | 'classic' | 'compact'

const TEMPLATE_PRESETS: Record<
  TemplateId,
  {
    label: string
    tag: string
    atsScore: number
    jdMatch: number
    accentFont: string
    summary: string
    bullets: string[]
  }
> = {
  executive: {
    label: 'Executive',
    tag: 'ATS MONOCHROME',
    atsScore: 93,
    jdMatch: 87,
    accentFont: 'font-sans',
    summary:
      'Backend engineer building distributed FastAPI services, streaming AI pipelines, and reliable cloud APIs.',
    bullets: [
      'Engineered 7-agent LangGraph resume pipeline cutting manual tailoring time by 80%.',
      'Integrated GitHub OAuth + Supermemory semantic ranking across private & public repositories.',
    ],
  },
  modern: {
    label: 'Modern',
    tag: 'TECH MINIMAL',
    atsScore: 91,
    jdMatch: 89,
    accentFont: 'font-mono',
    summary:
      'Full-stack systems builder shipping TypeScript UIs, async Python microservices, and automated CI checks.',
    bullets: [
      'Architected SSE-streamed generation with live ATS scoring and PDF verification loops.',
      'Automated column-aware PDF resume parsing with PyMuPDF and Groq structuring.',
    ],
  },
  classic: {
    label: 'Classic',
    tag: 'SERIF ACADEMIC',
    atsScore: 90,
    jdMatch: 84,
    accentFont: 'font-serif',
    summary:
      'Applied ML engineer focusing on retrieval-augmented generation, evaluation harnesses, and reproducible tooling.',
    bullets: [
      'Built deterministic LaTeX verification checks ensuring zero hallucinated experience claims.',
      'Designed composite project re-ranking combining vector similarity and stack overlap.',
    ],
  },
  compact: {
    label: 'Compact',
    tag: 'DENSE SINGLE-PAGE',
    atsScore: 92,
    jdMatch: 86,
    accentFont: 'font-sans',
    summary:
      'Senior platform engineer delivering low-latency APIs, encrypted secret storage, and multi-provider LLM routing.',
    bullets: [
      'Implemented per-user Fernet secret storage with Gemini + Groq fallback chains.',
      'Maintained 100% single-page PDF layout compliance across 4 LaTeX templates.',
    ],
  },
}

const TRACE_LANES = [
  {
    id: 'web_search',
    stage: '01 · web_search',
    provider: 'Tavily',
    offset: '0%',
    width: '18%',
    duration: '0.8s',
    note: 'Researches company engineering stack & official website domain context.',
  },
  {
    id: 'summary',
    stage: '02 · summary',
    provider: 'Gemini',
    offset: '18%',
    width: '18%',
    duration: '0.7s',
    note: 'Distills job description into core skills, focus areas, and product domain.',
  },
  {
    id: 'profile',
    stage: '03 · profile',
    provider: 'MongoDB',
    offset: '36%',
    width: '14%',
    duration: '0.2s',
    note: 'Extracts verified work history, education, and links in parallel.',
  },
  {
    id: 'github',
    stage: '04 · github',
    provider: 'Supermemory',
    offset: '36%',
    width: '22%',
    duration: '0.5s',
    note: 'Searches Top-8 synced GitHub memories & re-ranks down to Top-4 projects.',
  },
  {
    id: 'generate',
    stage: '05 · generate',
    provider: 'Gemini + LaTeX',
    offset: '58%',
    width: '20%',
    duration: '1.1s',
    note: 'Tailors verified bullets and renders the selected LaTeX template.',
  },
  {
    id: 'review',
    stage: '06 · review',
    provider: 'ATS MCP',
    offset: '78%',
    width: '22%',
    duration: '0.9s',
    note: 'Compiles PDF and verifies ATS > 80 and JD Match > 75 before export.',
  },
]

export default function ResumeLabStage() {
  const [tab, setTab] = useState<LabTab>('resume')
  const [template, setTemplate] = useState<TemplateId>('executive')
  const [activeLane, setActiveLane] = useState(TRACE_LANES[3])

  const preset = TEMPLATE_PRESETS[template]

  return (
    <div className="resume-lab-stage" aria-label="Interactive resume lab preview">
      <div className="resume-lab-topbar">
        <div className="resume-lab-tabs" role="tablist" aria-label="Lab preview modes">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'resume'}
            onClick={() => setTab('resume')}
            className={`resume-lab-tab ${tab === 'resume' ? 'active' : ''}`}
          >
            <FileText className="w-3.5 h-3.5" aria-hidden="true" />
            Resume
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'trace'}
            onClick={() => setTab('trace')}
            className={`resume-lab-tab ${tab === 'trace' ? 'active' : ''}`}
          >
            <GitBranch className="w-3.5 h-3.5" aria-hidden="true" />
            Agent Trace
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'latex'}
            onClick={() => setTab('latex')}
            className={`resume-lab-tab ${tab === 'latex' ? 'active' : ''}`}
          >
            <Code2 className="w-3.5 h-3.5" aria-hidden="true" />
            LaTeX
          </button>
        </div>

        <span className="resume-lab-pill">
          <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
          ATS {preset.atsScore} · MATCH {preset.jdMatch}
        </span>
      </div>

      <div className="resume-lab-body">
        {tab === 'resume' && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--landing-cool-text)]">
                {preset.tag}
              </span>
              <div className="flex flex-wrap gap-1" role="group" aria-label="Select sample template">
                {(Object.keys(TEMPLATE_PRESETS) as TemplateId[]).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setTemplate(key)}
                    className={`px-2 py-0.5 rounded text-[10px] font-mono border transition-colors ${
                      template === key
                        ? 'bg-[var(--landing-accent)] text-white border-[var(--landing-accent)]'
                        : 'bg-[var(--landing-paper)] text-[var(--landing-cool-text)] border-[var(--landing-cool-line)] hover:border-[var(--landing-accent)]'
                    }`}
                  >
                    {TEMPLATE_PRESETS[key].label}
                  </button>
                ))}
              </div>
            </div>

            <div className="rounded-md border border-[var(--landing-cool-line)] bg-[var(--landing-paper)] p-4 space-y-3">
              <div className="flex items-start justify-between gap-3 pb-2.5 border-b border-[var(--landing-line-soft)]">
                <div>
                  <h3 className={`text-sm font-bold text-[var(--landing-brand)] ${preset.accentFont}`}>
                    Aarav Mehta
                  </h3>
                  <p className="text-[11px] font-mono text-[var(--landing-cool-text)]">
                    Senior Backend &amp; AI Systems Engineer · github.com/aaravm
                  </p>
                </div>
                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-[var(--landing-lab-sky)] text-[var(--landing-accent)] border border-[var(--landing-lab-border)]">
                  1-PAGE PDF
                </span>
              </div>

              <p className="text-[11px] leading-relaxed text-[var(--landing-text)]">
                {preset.summary}
              </p>

              <div className="space-y-1.5 pt-1">
                <div className="text-[10px] font-mono uppercase tracking-wider text-[var(--landing-kicker)]">
                  Selected Projects (GitHub + Profile)
                </div>
                {preset.bullets.map((bullet) => (
                  <div
                    key={bullet}
                    className="flex items-start gap-2 text-[11px] leading-snug text-[var(--landing-strong)]"
                  >
                    <Check className="w-3 h-3 mt-0.5 flex-shrink-0 text-[var(--landing-accent)]" aria-hidden="true" />
                    <span>{bullet}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {tab === 'trace' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between text-[10px] font-mono text-[var(--landing-cool-text)]">
              <span>LANGGRAPH PIPELINE TIMELINE</span>
              <span>PARALLEL SUPERSTEP · ~4.2s</span>
            </div>

            <div className="space-y-1.5 rounded-md border border-[var(--landing-cool-line)] bg-[var(--landing-paper)] p-3">
              {TRACE_LANES.map((lane) => {
                const selected = activeLane.id === lane.id
                return (
                  <button
                    key={lane.id}
                    type="button"
                    onClick={() => setActiveLane(lane)}
                    className={`w-full grid grid-cols-[135px_1fr_36px] items-center gap-2 px-1.5 py-1 rounded text-left transition-colors ${
                      selected ? 'bg-[var(--landing-lab-sky)]' : 'hover:bg-[var(--landing-hover)]'
                    }`}
                  >
                    <span className="font-mono text-[10px] text-[var(--landing-brand)] truncate">
                      {lane.stage}
                    </span>
                    <span className="relative h-4 rounded bg-[var(--landing-surface-cool)] border border-[var(--landing-line-soft)] overflow-hidden">
                      <span
                        className="absolute inset-y-0.5 rounded-sm bg-[var(--landing-accent)] opacity-85"
                        style={{ left: lane.offset, width: lane.width }}
                      />
                    </span>
                    <span className="font-mono text-[10px] text-[var(--landing-cool-text)] text-right">
                      {lane.duration}
                    </span>
                  </button>
                )
              })}
            </div>

            <div className="rounded-md border border-[var(--landing-lab-border)] bg-[var(--landing-lab-sky)] px-3 py-2.5 text-xs">
              <div className="flex items-center justify-between font-mono text-[10px] text-[var(--landing-accent)] mb-1">
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <Cpu className="w-3 h-3" aria-hidden="true" />
                  {activeLane.stage}
                </span>
                <span>{activeLane.provider}</span>
              </div>
              <p className="text-[11px] text-[var(--landing-cool-strong)] leading-relaxed">
                {activeLane.note}
              </p>
            </div>
          </div>
        )}

        {tab === 'latex' && (
          <div className="rounded-md border border-[var(--landing-cool-line)] bg-[var(--landing-paper)] overflow-hidden">
            <div className="flex items-center justify-between px-3 py-2 border-b border-[var(--landing-line-soft)] bg-[var(--landing-surface)] font-mono text-[10px] text-[var(--landing-cool-text)]">
              <span>resume_{template}.tex</span>
              <span>pdflatex / latexonline</span>
            </div>
            <pre className="p-3 text-[11px] leading-relaxed font-mono text-[var(--landing-cool-strong)] overflow-x-auto">
{`\\section{Selected Projects}
\\resumeProjectHeading
  {\\textbf{resume-builder} $|$ \\emph{Python, FastAPI, LangGraph}}
  {github.com/aaravm}
\\resumeItemListStart
  \\resumeItem{Built 7-agent JD tailoring pipeline with live ATS audit.}
  \\resumeItem{Synced GitHub repos via Supermemory + Top-4 reranker.}
\\resumeItemListEnd`}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}
