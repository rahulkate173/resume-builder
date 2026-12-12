import { useEffect, useState } from 'react'
import { Pause, Play, Sparkles, Terminal } from 'lucide-react'

const RESUME_FRAMES = [
  `          ⣀⣤⣶⣶⣦⣤⡀      ✦
      ⢀⣴⣿⡿⠿⠛⠛⠿⣿⣷⣄    ⠁
     ⢠⣿⡟⠁  ⣀⣀⣀⡀ ⠙⢿⣧     ⣀⣀
    ⢀⣿⡏   ⣰⣿⣿⣿⣿⣦  ⢻⣧   ⣾⣿⣿⡇
    ⢸⣿⡇   ⣿⣿⣿⣿⣿⣿  ⢸⣿   ⠈⠉⠉
    ⢸⣿⡇   ⠙⢿⣿⣿⡿⠋  ⢸⣿
     ⠻⣿⣦⡀   ⠉⠉   ⢀⣴⣿⠏
    ⢠⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⡄
    │ ▓▓▓▓▓▓▓▓▓▓▓▓▓  buildcv.tex │
    │ ░░░░░░░░░  ATS 98/100      │
    │ █████████  pdflatex: 0 err │
    │ ░░░░░░░    github: synced  │
    │ ▓▓▓▓▓▓▓▓▓  jd-match: 96%   │
    └────────────────────────────┘`,
  `        ✦ ⣀⣤⣶⣶⣦⣤⡀      
      ⢀⣴⣿⡿⠿⠛⠛⠿⣿⣷⣄  ✦ 
     ⢠⣿⡟⠁  ⣀⣀⣀⡀ ⠙⢿⣧     ⣀⣀
    ⢀⣿⡏   ⣰⣿⣿⣿⣿⣦  ⢻⣧   ⣾⣿⣿⡇
    ⢸⣿⡇   ⣿⣿⣿⣿⣿⣿  ⢸⣿    ⠉⠉
    ⢸⣿⡇   ⠙⢿⣿⣿⡿⠋  ⢸⣿   ·
     ⠻⣿⣦⡀   ⠉⠉   ⢀⣴⣿⠏
    ⢠⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⣤⡄
    │ ▓▓▓▓▓▓▓▓▓▓▓▓▓  buildcv.tex │
    │ ██████████ ATS 98/100      │
    │ ▓▓▓▓▓▓▓▓▓  pdflatex: 0 err │
    │ ░░░░░░░░░  github: synced  │
    │ ██████████ jd-match: 96%   │
    └────────────────────────────┘`,
]

const LATEX_FRAMES = [
  `   ┌─[ langgraph :: 7-agent ]──┐
   │  tavily ──▶ jd_distill     │
   │     │                      │
   │     ▼                      │
   │  github_sync ──▶ rerank    │
   │     │                      │
   │     ▼                      │
   │  latex_gen ──▶ pdflatex    │
   │     │                      │
   │     ▼                      │
   │  [✓] 1-page PDF · 420ms    │
   └────────────────────────────┘
      ⠁⠂⠄⠈⠐⠠⢀⣀⣤⣶⣿⠿⠛⠉`,
  `   ┌─[ langgraph :: 7-agent ]──┐
   │  tavily ──▶ jd_distill  ✦  │
   │     │                      │
   │     ▼                      │
   │  github_sync ──▶ rerank ✦  │
   │     │                      │
   │     ▼                      │
   │  latex_gen ──▶ pdflatex    │
   │     │                      │
   │     ▼                      │
   │  [✓] 98/100 ATS · 0 warn   │
   └────────────────────────────┘
      ⠉⠛⠿⣿⣶⣤⣀⡀⠠⠐⠈⠄⠂⠁`,
]

export default function AsciiResumeArt() {
  const [paused, setPaused] = useState(false)
  const [mode, setMode] = useState<'document' | 'pipeline'>('document')
  const [frameIndex, setFrameIndex] = useState(0)

  useEffect(() => {
    if (paused) return
    const timer = window.setInterval(() => {
      setFrameIndex((prev) => (prev + 1) % 2)
    }, 1100)
    return () => window.clearInterval(timer)
  }, [paused])

  const frames = mode === 'document' ? RESUME_FRAMES : LATEX_FRAMES

  return (
    <div className="landing-ascii-stage" aria-label="Interactive ASCII resume illustration">
      <div className="w-full flex items-center justify-between text-[11px] font-mono text-[var(--landing-muted)] pb-2 border-b border-[var(--landing-line-soft)]">
        <span>{mode === 'document' ? 'resume.ascii' : 'pipeline.ascii'}</span>
        <span className="inline-flex items-center gap-1.5">
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              paused ? 'bg-[var(--landing-muted)]' : 'bg-[var(--landing-accent)]'
            }`}
          />
          {paused ? 'paused' : 'live'}
        </span>
      </div>

      <pre
        className="my-4 font-mono text-[11.5px] sm:text-[12.5px] leading-[1.35] text-[var(--landing-brand)] select-none overflow-x-auto max-w-full"
        aria-hidden="true"
      >
        {frames[frameIndex]}
      </pre>

      <div className="w-full flex items-center justify-between pt-2 border-t border-[var(--landing-line-soft)]">
        <span className="font-mono text-[10px] text-[var(--landing-muted)]">
          braille · mono · zero-overflow
        </span>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setPaused((prev) => !prev)}
            aria-label={paused ? 'Play ASCII animation' : 'Pause ASCII animation'}
            title={paused ? 'Play animation' : 'Pause animation'}
            className="inline-flex items-center justify-center w-7 h-7 rounded-md border border-[var(--landing-line)] bg-[var(--landing-surface)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
          >
            {paused ? <Play className="w-3 h-3" /> : <Pause className="w-3 h-3" />}
          </button>
          <button
            type="button"
            onClick={() => setMode((prev) => (prev === 'document' ? 'pipeline' : 'document'))}
            aria-label="Toggle ASCII illustration mode"
            title="Switch ASCII view"
            className="inline-flex items-center justify-center w-7 h-7 rounded-md border border-[var(--landing-line)] bg-[var(--landing-surface)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
          >
            {mode === 'document' ? (
              <Terminal className="w-3 h-3" />
            ) : (
              <Sparkles className="w-3 h-3" />
            )}
          </button>
        </div>
      </div>
    </div>
  )
}
