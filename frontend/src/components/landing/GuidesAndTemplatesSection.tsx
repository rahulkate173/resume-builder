import { useState } from 'react'
import { ArrowRight, ChevronDown } from 'lucide-react'
import { Link } from 'react-router-dom'

interface GuideItem {
  id: string
  title: string
  question: string
  answer: string
  latexHint: string
}

const GUIDE_ITEMS: GuideItem[] = [
  {
    id: 'swe-new-grad',
    title: 'SWE New Grad',
    question: 'How many bullet points fit cleanly on one page?',
    answer:
      'Aim for 3–4 impact bullets per internship and 2–3 per featured GitHub project, keeping each line under ~105 characters so nothing wraps to orphan words.',
    latexHint: '\\resumeItem{Built async FastAPI worker cutting PDF export latency by 38\\%.}',
  },
  {
    id: 'ai-ml',
    title: 'AI / ML Engineer',
    question: 'Should papers and open-source models go above experience?',
    answer:
      'For research roles, place Selected Publications & Open-Source Models directly beneath Education; for applied ML roles, lead with production experience first.',
    latexHint: '\\section{Selected Publications \\& Models}',
  },
  {
    id: 'github-sync',
    title: 'GitHub Auto-Sync',
    question: 'How does semantic repo caching turn commits into impact bullets?',
    answer:
      'BuildCV caches repository READMEs and stack metadata in Supermemory, ranks the Top-4 repositories against the target JD, and drafts grounded bullets from real code.',
    latexHint: '% Ranked #1 for JD: repo=resume-builder (score=0.94)',
  },
  {
    id: 'ats-parsing',
    title: 'ATS Parsing',
    question: 'Why do two-column tables break legacy applicant tracking systems?',
    answer:
      'Table-based layouts often scramble reading order when PDF text extractors scan left-to-right across columns. Single-column or semantic LaTeX macros preserve linear flow.',
    latexHint: '\\resumeSubheading{Software Engineer}{2025 -- Present}{Acme Corp}{Remote}',
  },
  {
    id: 'latex-compile',
    title: 'LaTeX Compilation',
    question: 'How do you keep zero-overflow spacing across custom margins?',
    answer:
      'Every tailored draft runs through pdflatex / latexonline verification to confirm single-page bounds and zero overfull hbox warnings before saving.',
    latexHint: '\\usepackage[left=0.55in,right=0.55in,top=0.5in,bottom=0.5in]{geometry}',
  },
  {
    id: 'role-tailoring',
    title: 'Role Tailoring',
    question: 'Does keyword density hurt human recruiter readability?',
    answer:
      'Keyword stuffing fails human review. BuildCV pairs ATS skill checks with XYZ-style impact phrasing so both automated parsers and hiring managers scan smoothly.',
    latexHint: '\\textbf{Skills:} Python, TypeScript, FastAPI, LangGraph, MongoDB, Docker',
  },
]

export default function GuidesAndTemplatesSection() {
  const [openId, setOpenId] = useState<string | null>(GUIDE_ITEMS[0].id)

  return (
    <section className="landing-section" id="guides">
      <div className="max-w-2xl mb-8">
        <span className="landing-kicker">Master ATS &amp; LaTeX</span>
        <h2>Tailor it, preview it, then compile the PDF.</h2>
        <p className="text-[15px] text-[var(--landing-text)] leading-relaxed m-0">
          Templates and guides, from New Grad SWE to ML Research. Each targets one role archetype
          with real LaTeX output.
        </p>
      </div>

      <div className="divide-y divide-[var(--landing-line)] border-y border-[var(--landing-line)]">
        {GUIDE_ITEMS.map((item) => {
          const isOpen = openId === item.id
          return (
            <div key={item.id}>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpenId(isOpen ? null : item.id)}
                className="w-full py-4 px-1 flex items-center justify-between gap-4 text-left hover:bg-[var(--landing-surface)] transition-colors"
              >
                <div className="grid grid-cols-1 sm:grid-cols-[190px_1fr] gap-1 sm:gap-4 items-baseline flex-1 min-w-0">
                  <span className="font-semibold text-sm text-[var(--landing-brand)]">
                    {item.title}
                  </span>
                  <span className="text-sm text-[var(--landing-text)]">
                    {item.question}
                  </span>
                </div>
                <ChevronDown
                  className={`w-4 h-4 flex-shrink-0 text-[var(--landing-muted)] transition-transform duration-150 ${
                    isOpen ? 'rotate-180 text-[var(--landing-accent)]' : ''
                  }`}
                  aria-hidden="true"
                />
              </button>

              {isOpen && (
                <div className="pb-4 px-2 sm:pl-[206px] space-y-2.5">
                  <p className="text-xs sm:text-[13px] text-[var(--landing-text)] leading-relaxed m-0">
                    {item.answer}
                  </p>
                  <pre className="rounded border border-[var(--landing-line)] bg-[var(--landing-surface)] px-3 py-2 font-mono text-[11px] text-[var(--landing-strong)] overflow-x-auto">
                    {item.latexHint}
                  </pre>
                </div>
              )}
            </div>
          )
        })}
      </div>

      <div className="flex flex-wrap items-center gap-4 pt-6 text-xs sm:text-sm font-medium">
        <a
          href="#inside-studio"
          className="inline-flex items-center gap-1 text-[var(--landing-accent)] hover:underline underline-offset-4"
        >
          All templates <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
        </a>
        <span className="text-[var(--landing-line)]" aria-hidden="true">|</span>
        <Link
          to="/jd-resume"
          className="inline-flex items-center gap-1 text-[var(--landing-ink)] hover:text-[var(--landing-accent)] hover:underline underline-offset-4"
        >
          ATS benchmarks &amp; examples <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
        </Link>
      </div>
    </section>
  )
}
