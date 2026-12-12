const SKILL_BARS = [
  { label: 'FastAPI', pct: 98 },
  { label: 'LangGraph', pct: 95 },
  { label: 'LaTeX / PDF', pct: 100 },
  { label: 'TypeScript', pct: 94 },
]

export default function FeatureBreakdownSection() {
  return (
    <section className="landing-section" id="features-breakdown">
      <div className="max-w-2xl">
        <span className="landing-kicker">Diagnostics</span>
        <h2>See where resumes stall, what ATS parses, and what changes on the next edit.</h2>
      </div>

      <div className="landing-features">
        {/* Col 1 — Find the gap */}
        <article>
          <div className="rounded-lg border border-[var(--landing-line)] bg-[var(--landing-surface)] p-3.5 space-y-2 mb-4">
            <div className="font-mono text-[11px] font-semibold text-[var(--landing-brand)]">
              JD Match · missing impact metric
            </div>
            <div className="rounded border border-[var(--landing-line-soft)] bg-[var(--landing-paper)] p-2.5 font-mono text-[11px] space-y-1.5">
              <div className="px-1.5 py-0.5 rounded bg-red-500/10 text-red-700 dark:text-red-300">
                - Built backend APIs for users
              </div>
              <div className="px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-700 dark:text-emerald-300">
                + Engineered async FastAPI APIs (-42% p99 latency)
              </div>
            </div>
          </div>
          <h3>Find the gap</h3>
          <p>
            Spot weak, unquantified bullets and missing job-description requirements before a
            recruiter or parser ever sees your PDF.
          </p>
        </article>

        {/* Col 2 — Follow the keywords */}
        <article>
          <div className="rounded-lg border border-[var(--landing-line)] bg-[var(--landing-surface)] p-3.5 space-y-2.5 mb-4">
            <div className="font-mono text-[11px] font-semibold text-[var(--landing-brand)]">
              ATS Parser · skill weights · 98% match
            </div>
            <div className="space-y-1.5">
              {SKILL_BARS.map(({ label, pct }) => (
                <div key={label} className="grid grid-cols-[84px_1fr_34px] items-center gap-2 font-mono text-[10px]">
                  <span className="text-[var(--landing-text)] truncate">{label}</span>
                  <div className="h-2 rounded-full bg-[var(--landing-line-soft)] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-[var(--landing-accent)]"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <span className="text-right text-[var(--landing-brand)]">{pct}%</span>
                </div>
              ))}
            </div>
          </div>
          <h3>Follow the keywords</h3>
          <p>
            Inspect exact keyword weights extracted from the target job description and verify how
            each skill maps to your projects.
          </p>
        </article>

        {/* Col 3 — Test your tailoring */}
        <article>
          <div className="rounded-lg border border-[var(--landing-line)] bg-[var(--landing-surface)] p-3.5 space-y-3 mb-4">
            <div className="font-mono text-[11px] font-semibold text-[var(--landing-brand)]">
              Before vs After · ATS Score
            </div>
            <div className="flex items-center justify-between gap-2 rounded-md border border-[var(--landing-line-soft)] bg-[var(--landing-paper)] px-3 py-2.5">
              <span className="inline-flex items-center px-2.5 py-1 rounded-full font-mono text-xs font-semibold bg-amber-500/10 border border-amber-500/25 text-amber-700 dark:text-amber-300">
                v1: 64%
              </span>
              <span className="font-mono text-xs text-[var(--landing-muted)]">→</span>
              <span className="inline-flex items-center px-2.5 py-1 rounded-full font-mono text-xs font-semibold bg-emerald-500/10 border border-emerald-500/25 text-emerald-700 dark:text-emerald-300">
                v2: 96%
              </span>
            </div>
            <div className="font-mono text-[10px] text-[var(--landing-muted)]">
              0 overflow warnings · 1-page verified
            </div>
          </div>
          <h3>Test your tailoring</h3>
          <p>
            Compare baseline vs. tailored drafts side-by-side with deterministic ATS scoring and
            live LaTeX PDF compilation checks.
          </p>
        </article>
      </div>
    </section>
  )
}
