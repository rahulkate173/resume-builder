import { useEffect, useState, useRef } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  Search, Building2, Sparkles, ArrowRight,
  CheckCircle2, Loader2, AlertCircle, MinusCircle,
  ChevronDown, X, ExternalLink, Download, RefreshCw,
  FolderGit2, ArrowLeft, Star, Lock, Globe
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  extractApiErrorMessage,
  jdResumeApi,
  resumeApi,
  type JDGitHubRepoCandidate,
  type JDHITLOptions,
  type JDPrepareResponse,
  type JDProfileExperienceCandidate,
  type JDProfileProjectCandidate,
} from '@/api/client'
import ResumeFormatSelector from '@/components/editor/ResumeFormatSelector'

interface PipelineStep {
  agent: string
  message: string
  percent: number
  data?: Record<string, unknown>
  ts?: string
  type?: string
  status?: 'running' | 'completed' | 'failed' | 'skipped'
}

const AGENT_META: Record<string, { label: string }> = {
  web_search: { label: 'Tavily Web Search' },
  summary:    { label: 'JD Signal Extract' },
  profile:    { label: 'Profile & Skills.md' },
  github:     { label: 'SuperMemory & GitHub' },
  generate:   { label: 'Gemini Main Model' },
  review:     { label: 'Groq Verifier + MCP' },
  pdf:        { label: 'PDF Agent' },
  save:       { label: 'Save' },
  pipeline:   { label: 'Pipeline' },
}

type StepStatus = 'running' | 'completed' | 'failed' | 'skipped'

function getStepStatus(step: PipelineStep, isRunning: boolean, isLast: boolean): StepStatus {
  if (step.status) return step.status
  if (isRunning && isLast) return 'running'
  return 'completed'
}

function StepStatusIcon({ status }: { status: StepStatus }) {
  if (status === 'failed') return <AlertCircle className="w-4 h-4 flex-shrink-0 mt-0.5 text-red-400" />
  if (status === 'skipped') return <MinusCircle className="w-4 h-4 flex-shrink-0 mt-0.5 text-amber-400" />
  if (status === 'running') return <Loader2 className="w-4 h-4 flex-shrink-0 mt-0.5 animate-spin text-amber-400" />
  return <CheckCircle2 className="w-4 h-4 flex-shrink-0 mt-0.5 text-emerald-400" />
}

function stepStatusClasses(status: StepStatus) {
  if (status === 'failed') return 'bg-red-500/10 border-red-500/30'
  if (status === 'skipped' || status === 'running') return 'bg-amber-500/10 border-amber-500/30'
  return 'bg-emerald-500/10 border-emerald-500/30'
}

function mergePipelineStep(prev: PipelineStep[], nextStep: PipelineStep): PipelineStep[] {
  if (nextStep.type === 'done') {
    return prev
  }
  const runningIdx = prev.findIndex(
    (item) => item.agent === nextStep.agent && item.status === 'running'
  )
  if (runningIdx !== -1) {
    return prev.map((item, idx) => (idx === runningIdx ? nextStep : item))
  }
  const last = prev[prev.length - 1]
  if (last && last.agent === nextStep.agent) {
    return [...prev.slice(0, -1), nextStep]
  }
  return [...prev, nextStep]
}

export default function JDResumePage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const abortRef = useRef<AbortController | null>(null)
  const initialTemplateParam = searchParams.get('template')?.trim()

  const [form, setForm] = useState({
    jobRole: '',
    company: '',
    companyUrl: '',
    jobDescription: '',
    templateKey: initialTemplateParam || 'executive',
  })
  const [running, setRunning]         = useState(false)
  const [done, setDone]               = useState(false)
  const [steps, setSteps]             = useState<PipelineStep[]>([])
  const [percent, setPercent]         = useState(0)
  const [elapsedSecs, setElapsedSecs] = useState(0)
  const [finalData, setFinalData]     = useState<Record<string, unknown> | null>(null)
  const [showJd, setShowJd]           = useState(false)
  const [downloading, setDownloading] = useState(false)

  useEffect(() => {
    if (!running) {
      setElapsedSecs(0)
      return
    }
    const timer = window.setInterval(() => {
      setElapsedSecs((prev) => prev + 1)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [running])

  // HITL review state
  const [preparing, setPreparing]               = useState(false)
  const [researchingCompany, setResearchingCompany] = useState(false)
  const [hitlData, setHitlData]                 = useState<JDPrepareResponse | null>(null)
  const [verifiedCompanyInfo, setVerifiedCompanyInfo] = useState('')
  const [maxProjects, setMaxProjects]           = useState(2)
  const [selectedProfileIdx, setSelectedProfileIdx] = useState<number[]>([])
  const [selectedRepoUrls, setSelectedRepoUrls] = useState<string[]>([])
  const [selectedExpIdx, setSelectedExpIdx]     = useState<number[]>([])
  const [skillsText, setSkillsText]             = useState('')
  const [humanFeedback, setHumanFeedback]       = useState('')
  const [userPrompt, setUserPrompt]             = useState('')
  const [reviewDraftBeforeVerify, setReviewDraftBeforeVerify] = useState(false)
  const [pausedThreadId, setPausedThreadId]     = useState<string | null>(null)
  const [pausedHitlPayload, setPausedHitlPayload] = useState<Record<string, unknown> | null>(null)

  const savedResumeId = typeof finalData?.resume_id === 'string' ? finalData.resume_id : ''

  const handleStreamResult = (result: Record<string, unknown>) => {
    if (result.type === 'hitl_required' && typeof result.thread_id === 'string') {
      const payload = (result.hitl_payload as Record<string, unknown> | undefined) || {}
      const plan = (payload.plan as Record<string, unknown> | undefined) || {}
      setPausedThreadId(result.thread_id)
      setPausedHitlPayload(payload)
      const planSkills = Array.isArray(plan.skills) ? (plan.skills as string[]) : []
      if (planSkills.length > 0 && !skillsText.trim()) {
        setSkillsText(planSkills.join(', '))
      }
      const planExp = Array.isArray(plan.work_experience)
        ? (plan.work_experience as JDProfileExperienceCandidate[])
        : []
      const planProjs = Array.isArray(plan.chosen_profile_projects)
        ? (plan.chosen_profile_projects as JDProfileProjectCandidate[])
        : []
      const planRepos = Array.isArray(plan.chosen_github_repos)
        ? (plan.chosen_github_repos as JDGitHubRepoCandidate[])
        : []
      const planCompanyInfo = String(plan.company_info || verifiedCompanyInfo || '')
      if (!verifiedCompanyInfo.trim() && planCompanyInfo) {
        setVerifiedCompanyInfo(planCompanyInfo)
      }
      if (!hitlData) {
        setSelectedProfileIdx(planProjs.map((_, idx) => idx))
        setSelectedRepoUrls(planRepos.map((r) => r.url || r.name))
        setSelectedExpIdx(planExp.map((_, idx) => idx))
        if (typeof plan.max_projects === 'number') {
          setMaxProjects(Math.max(0, Math.min(6, plan.max_projects)))
        }
      }
      setHitlData((prev) => prev || {
        company: form.company,
        company_url: form.companyUrl,
        job_role: form.jobRole,
        company_info: planCompanyInfo,
        tavily_used: true,
        summary: String(plan.summary || ''),
        github_username: '',
        github_fetch_status: 'completed',
        github_fetch_error: '',
        github_repos: planRepos,
        profile_projects: planProjs,
        profile_experience: planExp,
        profile_skills: planSkills,
        default_max_projects: Number(plan.max_projects ?? maxProjects),
      })
      toast((result.message as string) || 'Human-in-the-Loop review required.')
      return
    }

    if (result.type !== 'error' && typeof result.resume_id !== 'string') {
      throw new Error('Resume was generated, but could not be saved. Please try again.')
    }
    setFinalData(result)
    setHitlData(null)
    setPausedThreadId(null)
    setPausedHitlPayload(null)
    setDone(true)
    if (result.type === 'error') {
      toast.error((result.message as string) || 'Pipeline failed.')
    } else {
      toast.success('Resume generated successfully! 🎉')
    }
  }

  const startGeneration = async (hitlOptions?: JDHITLOptions) => {
    setRunning(true)
    setDone(false)
    setSteps([])
    setPercent(0)
    setFinalData(null)

    const ctrl = new AbortController()
    abortRef.current = ctrl

    try {
      const result = await jdResumeApi.streamGenerate(
        form.jobRole,
        form.company,
        form.jobDescription,
        (step) => {
          const received = step as unknown as PipelineStep
          const s = received.type === 'error'
            ? { ...received, agent: 'pipeline', status: 'failed' as const }
            : received
          setSteps((prev) => mergePipelineStep(prev, s))
          if (typeof s.percent === 'number') {
            const nextPct = s.percent
            setPercent((prev) => (received.type === 'error' ? nextPct : Math.max(prev, nextPct)))
          }
        },
        ctrl.signal,
        form.templateKey,
        hitlOptions,
      )
      handleStreamResult(result)
    } catch (err: unknown) {
      if ((err as Error).name !== 'AbortError') {
        const message = (err as Error).message || 'Something went wrong.'
        setFinalData({ type: 'error', message })
        setSteps((prev) => prev.some((step) => step.agent === 'pipeline' && step.status === 'failed')
          ? prev
          : [...prev, { agent: 'pipeline', message, percent, status: 'failed' }])
        setDone(true)
        toast.error(message)
      }
    } finally {
      setRunning(false)
    }
  }

  const resumePausedHitl = async (approved: boolean) => {
    if (!pausedThreadId || !hitlData) return
    setRunning(true)
    setDone(false)
    setSteps([])
    setPercent(0)
    setFinalData(null)

    const ctrl = new AbortController()
    abortRef.current = ctrl

    const chosenProfileProjects = hitlData.profile_projects.filter(
      (_, idx) => selectedProfileIdx.includes(idx)
    )
    const chosenGithubRepos = hitlData.github_repos.filter(
      (repo) => selectedRepoUrls.includes(repo.url || repo.name)
    )
    const expList = hitlData.profile_experience || []
    const chosenExperience = expList.filter((_, idx) => selectedExpIdx.includes(idx))
    const parsedSkills = skillsText
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)

    try {
      const result = await jdResumeApi.resumeHitl(
        {
          thread_id: pausedThreadId,
          approved,
          human_feedback: humanFeedback.trim(),
          user_prompt: userPrompt.trim(),
          template_key: form.templateKey,
          verified_company_info: verifiedCompanyInfo.trim() || undefined,
          selected_profile_projects: chosenProfileProjects,
          selected_github_repos: chosenGithubRepos,
          ...(expList.length > 0 ? { selected_experience: chosenExperience } : {}),
          ...(parsedSkills.length > 0 ? { selected_skills: parsedSkills } : {}),
          max_projects: maxProjects,
        },
        (step) => {
          const received = step as unknown as PipelineStep
          const s = received.type === 'error'
            ? { ...received, agent: 'pipeline', status: 'failed' as const }
            : received
          setSteps((prev) => mergePipelineStep(prev, s))
          if (typeof s.percent === 'number') {
            const nextPct = s.percent
            setPercent((prev) => (received.type === 'error' ? nextPct : Math.max(prev, nextPct)))
          }
        },
        ctrl.signal,
      )
      handleStreamResult(result)
    } catch (err: unknown) {
      if ((err as Error).name !== 'AbortError') {
        const message = (err as Error).message || 'Failed to resume HITL pipeline.'
        setFinalData({ type: 'error', message })
        setDone(true)
        toast.error(message)
      }
    } finally {
      setRunning(false)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.jobRole.trim() || !form.company.trim() || !form.jobDescription.trim()) {
      toast.error('Please fill in all three fields.')
      return
    }

    setPreparing(true)
    try {
      const cleanedUrl = form.companyUrl.trim() || undefined
      const { data } = await jdResumeApi.prepare(
        form.jobRole,
        form.company,
        form.jobDescription,
        cleanedUrl,
      )
      const initialMax = Math.max(0, Math.min(6, data.default_max_projects ?? 2))
      const profIndices: number[] = []
      for (let i = 0; i < data.profile_projects.length && profIndices.length < initialMax; i++) {
        profIndices.push(i)
      }
      const remaining = Math.max(0, initialMax - profIndices.length)
      const repoUrls = data.github_repos
        .slice(0, remaining)
        .map((r) => r.url || r.name)

      setHitlData(data)
      setVerifiedCompanyInfo(data.company_info)
      setMaxProjects(initialMax)
      setSelectedProfileIdx(profIndices)
      setSelectedRepoUrls(repoUrls)
      setSelectedExpIdx((data.profile_experience || []).map((_, idx) => idx))
      setSkillsText((data.profile_skills || []).join(', '))
      setHumanFeedback('')
      setUserPrompt('')
      setPausedThreadId(null)
      setPausedHitlPayload(null)
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Failed to fetch company info and GitHub repositories.'))
    } finally {
      setPreparing(false)
    }
  }

  const handleResearchCompany = async () => {
    if (!form.company.trim()) {
      toast.error('Enter a company name first.')
      return
    }
    setResearchingCompany(true)
    try {
      const cleanedUrl = form.companyUrl.trim() || undefined
      const { data } = await jdResumeApi.searchCompany(
        form.jobRole,
        form.company,
        form.jobDescription,
        cleanedUrl,
      )
      setVerifiedCompanyInfo(data.company_info)
      setHitlData((prev) => prev ? { ...prev, company: data.company, company_url: data.company_url, tavily_used: data.tavily_used } : prev)
      toast.success(`Updated company info for ${data.company}.`)
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Could not re-search company info.'))
    } finally {
      setResearchingCompany(false)
    }
  }

  const totalSelectedProjects = selectedProfileIdx.length + selectedRepoUrls.length

  const handleMaxProjectsChange = (nextRaw: number) => {
    const nextMax = Math.max(0, Math.min(6, nextRaw))
    setMaxProjects(nextMax)
    // Trim excess selections cleanly so total never exceeds nextMax
    setSelectedProfileIdx((prevProf) => {
      const keptProf = prevProf.slice(0, nextMax)
      const remaining = Math.max(0, nextMax - keptProf.length)
      setSelectedRepoUrls((prevRepos) => prevRepos.slice(0, remaining))
      return keptProf
    })
  }

  const toggleProfileProject = (idx: number) => {
    if (selectedProfileIdx.includes(idx)) {
      setSelectedProfileIdx((prev) => prev.filter((item) => item !== idx))
      return
    }
    if (totalSelectedProjects >= maxProjects) {
      toast.error(`Max ${maxProjects} project${maxProjects === 1 ? '' : 's'} allowed. Untick another project or raise the max limit.`)
      return
    }
    setSelectedProfileIdx((prev) => [...prev, idx])
  }

  const toggleGithubRepo = (key: string) => {
    if (selectedRepoUrls.includes(key)) {
      setSelectedRepoUrls((prev) => prev.filter((item) => item !== key))
      return
    }
    if (totalSelectedProjects >= maxProjects) {
      toast.error(`Max ${maxProjects} project${maxProjects === 1 ? '' : 's'} allowed. Untick another project or raise the max limit.`)
      return
    }
    setSelectedRepoUrls((prev) => [...prev, key])
  }

  const toggleExperienceItem = (idx: number) => {
    setSelectedExpIdx((prev) =>
      prev.includes(idx) ? prev.filter((item) => item !== idx) : [...prev, idx]
    )
  }

  const handleApproveAndGenerate = async () => {
    if (!hitlData) return
    if (pausedThreadId) {
      await resumePausedHitl(true)
      return
    }
    const chosenProfileProjects: JDProfileProjectCandidate[] = hitlData.profile_projects.filter(
      (_, idx) => selectedProfileIdx.includes(idx)
    )
    const chosenGithubRepos: JDGitHubRepoCandidate[] = hitlData.github_repos.filter(
      (repo) => selectedRepoUrls.includes(repo.url || repo.name)
    )
    const expList = hitlData.profile_experience || []
    const chosenExperience = expList.filter((_, idx) => selectedExpIdx.includes(idx))
    const parsedSkills = skillsText
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
    await startGeneration({
      ...(form.companyUrl.trim() ? { companyUrl: form.companyUrl.trim() } : {}),
      verifiedCompanyInfo: verifiedCompanyInfo.trim() || `${form.company} — ${form.jobRole}`,
      selectedProfileProjects: chosenProfileProjects,
      selectedGithubRepos: chosenGithubRepos,
      ...(expList.length > 0 ? { selectedExperience: chosenExperience } : {}),
      ...(parsedSkills.length > 0 ? { selectedSkills: parsedSkills } : {}),
      maxProjects,
      ...(humanFeedback.trim() ? { humanFeedback: humanFeedback.trim() } : {}),
      ...(userPrompt.trim() ? { userPrompt: userPrompt.trim() } : {}),
      enableHitl: true,
      hitlApproved: !reviewDraftBeforeVerify,
    })
  }

  const handleCancel = () => {
    abortRef.current?.abort()
    setRunning(false)
    toast('Pipeline cancelled.', { icon: '🛑' })
  }

  const handleViewResume = () => {
    if (!savedResumeId) {
      toast.error('This generated resume was not saved and cannot be opened in the editor.')
      return
    }
    navigate(`/editor/${savedResumeId}`)
  }

  const handleDownloadPdf = async () => {
    if (!savedResumeId) { toast.error('This generated resume was not saved and cannot be downloaded.'); return }
    setDownloading(true)
    try {
      const resp = await resumeApi.exportPdf(savedResumeId)
      const blob = new Blob([resp.data], { type: 'application/pdf' })
      const url  = URL.createObjectURL(blob)
      const a    = document.createElement('a')
      a.href     = url
      a.download = `resume_${(finalData?.job_role as string || 'download').replace(/\s+/g, '_')}.pdf`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      toast.success('PDF downloaded!')
    } catch (err: unknown) {
      toast.error('PDF download failed — the LaTeX may still be compiling. Try again in a moment.')
      console.error(err)
    } finally {
      setDownloading(false)
    }
  }

  const handleReset = () => {
    setDone(false)
    setSteps([])
    setPercent(0)
    setFinalData(null)
    setHitlData(null)
  }

  return (
    <main className="app-page app-shell">
      <div className="app-frame">
        <div className="max-w-3xl mx-auto">

        {/* Header */}
        <div className="mb-8 border-b border-[var(--gf-line)] pb-6">
          <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--gf-accent)]">
            JD TAILORING
          </span>
          <h1 className="page-pixel-title text-2xl sm:text-4xl mt-1.5 mb-2.5">
            Create Resume with{' '}
            <span className="page-pixel-highlight">
              Job Description
            </span>
          </h1>
          <p className="text-[var(--gf-text)] text-sm max-w-xl leading-relaxed">
            Tailor your profile and GitHub projects to a target role with live ATS checks.
          </p>
        </div>

        {/* Form */}
        {!running && !done && !hitlData && (
          <form onSubmit={handleSubmit} className="card p-6 space-y-5 animate-slide-up">
            {/* Job Role */}
            <div>
              <label htmlFor="jd-job-role" className="label">Job Role</label>
              <div className="relative">
                <Building2 className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-zinc-600" />
                <input
                  id="jd-job-role"
                  type="text"
                  className="input pl-9"
                  placeholder="e.g. Senior Backend Engineer"
                  value={form.jobRole}
                  onChange={(e) => setForm({ ...form, jobRole: e.target.value })}
                  required
                />
              </div>
            </div>

            {/* Company Name */}
            <div>
              <label htmlFor="jd-company" className="label">Company Name</label>
              <div className="relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-zinc-600" />
                <input
                  id="jd-company"
                  type="text"
                  className="input pl-9"
                  placeholder="e.g. Google, Stripe, Vercel…"
                  value={form.company}
                  onChange={(e) => setForm({ ...form, company: e.target.value })}
                  required
                />
              </div>
              <p className="text-[11px] text-[var(--gf-muted)] mt-1">
                Used to research company context.
              </p>
            </div>

            {/* Company Website URL (optional) */}
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label htmlFor="jd-company-url" className="label mb-0">
                  Company Website URL
                </label>
                <span className="text-[11px] text-zinc-500">Optional</span>
              </div>
              <div className="relative">
                <Globe className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-zinc-600" />
                <input
                  id="jd-company-url"
                  type="url"
                  className="input pl-9"
                  placeholder="https://stripe.com (optional)"
                  value={form.companyUrl}
                  onChange={(e) => setForm({ ...form, companyUrl: e.target.value })}
                />
              </div>
              <p className="text-[11px] text-[var(--gf-muted)] mt-1">
                Optional. Helps pull accurate company context.
              </p>
            </div>

            {/* Resume format */}
            <ResumeFormatSelector
              id="jd-template"
              value={form.templateKey}
              onChange={(nextKey) => setForm({ ...form, templateKey: nextKey })}
            />

            {/* Job Description */}
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label htmlFor="jd-description" className="label mb-0">Job Description</label>
                <span className="text-[11px] text-zinc-600 font-mono">
                  {form.jobDescription.length}/10000
                </span>
              </div>
              <textarea
                id="jd-description"
                rows={8}
                className="textarea"
                placeholder="Paste the full job description here…&#10;&#10;The more detail you provide, the better the AI can tailor your resume."
                value={form.jobDescription}
                onChange={(e) => setForm({ ...form, jobDescription: e.target.value })}
                required
                minLength={10}
                maxLength={10000}
              />
            </div>

            <button
              id="jd-generate-btn"
              type="submit"
              disabled={preparing}
              className="btn-primary w-full justify-center py-3 text-base"
            >
              {preparing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
              {preparing ? 'Fetching Company & GitHub Projects…' : 'Review Company & Projects'}
              {!preparing && <ArrowRight className="w-4 h-4" />}
            </button>

            {preparing && (
              <div className="space-y-1.5" aria-live="polite">
                <div className="flex items-center justify-between text-[11px] font-mono text-[var(--gf-muted)]">
                  <span>Analyzing job description &amp; syncing projects…</span>
                  <span>In progress</span>
                </div>
                <div className="w-full h-1.5 rounded-full overflow-hidden bg-[var(--gf-surface-soft)] border border-[var(--gf-line)]">
                  <div className="h-full w-1/2 bg-[var(--gf-accent)] rounded-full animate-pulse" />
                </div>
              </div>
            )}

            <div className="flex items-center justify-between gap-3 pt-1">
              <p className="text-[11px] text-zinc-600">
                Verify company intel & pick GitHub projects before generating.
              </p>
              <button
                type="button"
                disabled={preparing}
                onClick={() => {
                  if (!form.jobRole.trim() || !form.company.trim() || !form.jobDescription.trim()) {
                    toast.error('Please fill in all three fields.')
                    return
                  }
                  const cleanedUrl = form.companyUrl.trim()
                  void startGeneration({
                    ...(cleanedUrl ? { companyUrl: cleanedUrl } : {}),
                    enableHitl: true,
                    hitlApproved: true,
                  })
                }}
                className="text-xs text-[var(--gf-muted)] hover:text-[var(--gf-brand)] underline underline-offset-4 whitespace-nowrap"
              >
                Skip review &amp; generate directly
              </button>
            </div>
          </form>
        )}

        {/* Human-in-the-Loop Verification Step */}
        {!running && !done && hitlData && (
          <div className="space-y-5 animate-slide-up">
            {pausedHitlPayload && pausedHitlPayload.stage === 'verification_failed' && (
              <div className="card p-4 border-red-500/30 bg-red-500/10 space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wider text-red-400">
                  Verifier Agent Requested Content Verification
                </p>
                <p className="text-xs text-[var(--gf-ink)]">
                  {String(pausedHitlPayload.feedback || pausedHitlPayload.generation_error || 'Resume verification failed. Review projects, work experience, skills, and retry with a new prompt.')}
                </p>
              </div>
            )}
            {pausedHitlPayload && pausedHitlPayload.stage === 'sample_review' && (
              <div className="card p-4 border-[var(--gf-accent-border)] bg-[var(--gf-accent-soft)] space-y-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-[var(--gf-accent)]">
                  Draft LaTeX Review · Approve for ATS Verification or Refine
                </p>
                {typeof pausedHitlPayload.plain_text_preview === 'string' && pausedHitlPayload.plain_text_preview && (
                  <pre className="text-[11px] font-mono text-[var(--gf-text)] bg-[var(--gf-surface)] border border-[var(--gf-line)] rounded-lg p-3 max-h-48 overflow-y-auto whitespace-pre-wrap">
                    {pausedHitlPayload.plain_text_preview}
                  </pre>
                )}
              </div>
            )}
            <div className="card bg-[var(--gf-surface)] border-[var(--gf-line)] p-6 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-[10px] font-mono uppercase tracking-widest text-emerald-400">
                    Human-in-the-Loop · Step 1 of 2
                  </span>
                  <h2 className="text-lg font-bold text-[var(--gf-brand)] mt-0.5">
                    Verify Company Info
                  </h2>
                </div>
                <span className="text-[11px] font-mono px-2.5 py-1 rounded-full border border-[var(--gf-line)] bg-[var(--gf-surface)] text-[var(--gf-muted)]">
                  {hitlData.tavily_used ? 'Web search' : 'Fallback company context'}
                </span>
              </div>

              <div className="flex flex-wrap gap-2 items-end">
                <div className="flex-1 min-w-[180px]">
                  <label htmlFor="hitl-company-name" className="label">Company Name</label>
                  <input
                    id="hitl-company-name"
                    type="text"
                    className="input"
                    value={form.company}
                    onChange={(e) => setForm({ ...form, company: e.target.value })}
                  />
                </div>
                <div className="flex-1 min-w-[200px]">
                  <label htmlFor="hitl-company-url" className="label">
                    Company Website URL <span className="text-zinc-500 font-normal">(optional)</span>
                  </label>
                  <input
                    id="hitl-company-url"
                    type="url"
                    className="input"
                    placeholder="https://company.com"
                    value={form.companyUrl}
                    onChange={(e) => setForm({ ...form, companyUrl: e.target.value })}
                  />
                </div>
                <button
                  type="button"
                  onClick={handleResearchCompany}
                  disabled={researchingCompany}
                  className="btn-secondary text-xs py-2.5"
                >
                  {researchingCompany
                    ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    : <RefreshCw className="w-3.5 h-3.5" />}
                  {researchingCompany ? 'Searching…' : 'Re-search Company'}
                </button>
              </div>

              <div>
                <label htmlFor="hitl-company-info" className="label">
                  Company Intel (edit if inaccurate or incomplete)
                </label>
                <textarea
                  id="hitl-company-info"
                  rows={4}
                  className="textarea text-xs leading-relaxed"
                  value={verifiedCompanyInfo}
                  onChange={(e) => setVerifiedCompanyInfo(e.target.value)}
                />
              </div>
            </div>

            <div className="card bg-[var(--gf-surface)] border-[var(--gf-line)] p-6 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <span className="text-[10px] font-mono uppercase tracking-widest text-[var(--gf-accent)]">
                    Human-in-the-Loop · Step 2 of 2
                  </span>
                  <h2 className="text-lg font-bold text-[var(--gf-brand)] mt-0.5 flex items-center gap-2">
                    <FolderGit2 className="w-4 h-4 text-[var(--gf-accent)]" />
                    Select Projects for Resume
                  </h2>
                  <p className="text-xs text-[var(--gf-muted)] mt-0.5">
                    Untick existing projects or pick fetched GitHub repositories up to your max limit.
                  </p>
                </div>

                <div className="flex items-center gap-3">
                  <label htmlFor="hitl-max-projects" className="text-xs text-[var(--gf-muted)] whitespace-nowrap">
                    Max projects:
                  </label>
                  <input
                    id="hitl-max-projects"
                    type="number"
                    min={0}
                    max={6}
                    value={maxProjects}
                    onChange={(e) => handleMaxProjectsChange(Number.parseInt(e.target.value || '0', 10))}
                    className="input w-16 py-1.5 px-2 text-center font-mono text-xs"
                  />
                  <span className="text-xs font-mono px-2.5 py-1 rounded-full border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] text-[var(--gf-text)]">
                    {totalSelectedProjects} / {maxProjects} selected
                  </span>
                </div>
              </div>

              {pausedThreadId && (
                <ResumeFormatSelector
                  id="hitl-template"
                  value={form.templateKey}
                  onChange={(nextKey) => setForm({ ...form, templateKey: nextKey })}
                  compact
                />
              )}

              {/* Saved Profile Projects */}
              {hitlData.profile_projects.length > 0 && (
                <div className="space-y-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-[var(--gf-muted)]">
                    Saved Profile Projects
                  </p>
                  <div className="space-y-2">
                    {hitlData.profile_projects.map((proj, idx) => {
                      const checked = selectedProfileIdx.includes(idx)
                      const disabled = !checked && totalSelectedProjects >= maxProjects
                      return (
                        <label
                          key={`${proj.name}-${idx}`}
                          className={`flex items-start gap-3 p-3 rounded-lg border cursor-pointer transition-colors ${
                            checked
                              ? 'border-emerald-500/40 bg-emerald-500/5'
                              : disabled
                                ? 'border-[var(--gf-line)] bg-[var(--gf-surface-soft)] opacity-55 cursor-not-allowed'
                                : 'border-[var(--gf-line)] bg-[var(--gf-surface-soft)] hover:border-[var(--gf-control)]'
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggleProfileProject(idx)}
                            className="mt-0.5 accent-emerald-500"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="text-sm font-semibold text-[var(--gf-brand)]">{proj.name || 'Untitled Project'}</span>
                              {proj.tech_stack && (
                                <span className="text-[11px] font-mono text-[var(--gf-muted)]">{proj.tech_stack}</span>
                              )}
                            </div>
                            {proj.bullets && proj.bullets.length > 0 && (
                              <p className="text-xs text-[var(--gf-text)] mt-1 line-clamp-2">{proj.bullets[0]}</p>
                            )}
                          </div>
                        </label>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* Fetched GitHub Repositories */}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-[var(--gf-muted)]">
                    Fetched GitHub Repositories {hitlData.github_username ? `(@${hitlData.github_username})` : ''}
                  </p>
                  <div className="flex items-center gap-3">
                    {hitlData.github_fetch_status === 'failed' && (
                      <span className="text-[11px] text-amber-400">{hitlData.github_fetch_error}</span>
                    )}
                    <Link
                      to="/profile"
                      className="text-[11px] text-violet-300 hover:text-violet-200 underline underline-offset-4"
                    >
                      {hitlData.github_oauth_connected
                        ? 'Manage authorized private repos'
                        : 'Connect GitHub for private repos'}
                    </Link>
                  </div>
                </div>

                {hitlData.github_oauth_warning && (
                  <div className="p-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs text-amber-200 flex items-center justify-between gap-2">
                    <span>{hitlData.github_oauth_warning}</span>
                    <Link to="/profile" className="text-amber-300 underline whitespace-nowrap">
                      Reconnect
                    </Link>
                  </div>
                )}

                {hitlData.github_repos.length === 0 ? (
                  <p className="text-xs text-[var(--gf-muted)] p-3 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-surface-soft)]">
                    {hitlData.github_username
                      ? hitlData.github_fetch_error || 'No public non-fork repositories found.'
                      : 'Add your GitHub username on your Profile page to fetch repositories.'}
                  </p>
                ) : (
                  <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                    {hitlData.github_repos.map((repo) => {
                      const repoKey = repo.url || repo.name
                      const checked = selectedRepoUrls.includes(repoKey)
                      const disabled = !checked && totalSelectedProjects >= maxProjects
                      return (
                        <label
                          key={repoKey}
                          className={`flex items-start gap-3 p-3 rounded-lg border cursor-pointer transition-colors ${
                            checked
                              ? 'border-emerald-500/40 bg-emerald-500/5'
                              : disabled
                                ? 'border-[var(--gf-line)] bg-[var(--gf-surface-soft)] opacity-55 cursor-not-allowed'
                                : 'border-[var(--gf-line)] bg-[var(--gf-surface-soft)] hover:border-[var(--gf-control)]'
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggleGithubRepo(repoKey)}
                            className="mt-0.5 accent-emerald-500"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="text-sm font-semibold text-[var(--gf-brand)]">{repo.name}</span>
                              {repo.private && (
                                <span className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded bg-violet-500/15 border border-violet-500/30 text-violet-400">
                                  <Lock className="w-2.5 h-2.5" /> Private
                                </span>
                              )}
                              {repo.language && (
                                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[var(--gf-surface)] border border-[var(--gf-line)] text-[var(--gf-muted)]">
                                  {repo.language}
                                </span>
                              )}
                              {typeof repo.stars === 'number' && repo.stars > 0 && (
                                <span className="inline-flex items-center gap-0.5 text-[10px] font-mono text-amber-400">
                                  <Star className="w-3 h-3" /> {repo.stars}
                                </span>
                              )}
                              {typeof repo.relevance_score === 'number' && repo.relevance_score > 0 && (
                                <span className="text-[10px] font-mono text-emerald-400">
                                  JD match ({repo.relevance_score})
                                </span>
                              )}
                            </div>
                            {(repo.description || repo.context_summary) && (
                              <p className="text-xs text-[var(--gf-text)] mt-1">
                                {repo.description || repo.context_summary}
                              </p>
                            )}
                          </div>
                        </label>
                      )
                    })}
                  </div>
                )}
              </div>

              {/* Work Experience & Skills Review */}
              {hitlData.profile_experience && hitlData.profile_experience.length > 0 && (
                <div className="space-y-2 pt-2 border-t border-[var(--gf-line)]">
                  <p className="text-xs font-semibold uppercase tracking-wider text-[var(--gf-muted)]">
                    Work Experience
                  </p>
                  <div className="space-y-2">
                    {hitlData.profile_experience.map((exp, idx) => {
                      const checked = selectedExpIdx.includes(idx)
                      return (
                        <label
                          key={`${exp.company}-${exp.role}-${idx}`}
                          className={`flex items-start gap-3 p-3 rounded-lg border cursor-pointer transition-colors ${
                            checked
                              ? 'border-emerald-500/40 bg-emerald-500/5'
                              : 'border-[var(--gf-line)] bg-[var(--gf-surface-soft)] hover:border-[var(--gf-control)]'
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleExperienceItem(idx)}
                            className="mt-0.5 accent-emerald-500"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="text-sm font-semibold text-[var(--gf-brand)]">
                                {exp.role || 'Role'} @ {exp.company || 'Company'}
                              </span>
                              {exp.duration && (
                                <span className="text-[11px] font-mono text-[var(--gf-muted)]">{exp.duration}</span>
                              )}
                            </div>
                            {exp.bullets && exp.bullets.length > 0 && (
                              <p className="text-xs text-[var(--gf-text)] mt-1 line-clamp-2">{exp.bullets[0]}</p>
                            )}
                          </div>
                        </label>
                      )
                    })}
                  </div>
                </div>
              )}

              {(hitlData.profile_skills && hitlData.profile_skills.length > 0) || skillsText ? (
                <div className="space-y-1.5 pt-2 border-t border-[var(--gf-line)]">
                  <label htmlFor="hitl-skills" className="label">
                    Skills to Highlight (comma-separated)
                  </label>
                  <input
                    id="hitl-skills"
                    type="text"
                    className="input text-xs"
                    placeholder="Python, FastAPI, LangGraph, Docker"
                    value={skillsText}
                    onChange={(e) => setSkillsText(e.target.value)}
                  />
                </div>
              ) : null}

              {/* Human Feedback & Custom LaTeX Build Prompt */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-[var(--gf-line)]">
                <div>
                  <label htmlFor="hitl-human-feedback" className="label">
                    Human Feedback <span className="text-[var(--gf-muted)] font-normal">(optional)</span>
                  </label>
                  <textarea
                    id="hitl-human-feedback"
                    rows={2}
                    className="textarea text-xs"
                    placeholder="e.g. Emphasize distributed systems and quantization results"
                    value={humanFeedback}
                    onChange={(e) => setHumanFeedback(e.target.value)}
                  />
                </div>
                <div>
                  <label htmlFor="hitl-user-prompt" className="label">
                    Prompt for Building Resume in LaTeX <span className="text-[var(--gf-muted)] font-normal">(optional)</span>
                  </label>
                  <textarea
                    id="hitl-user-prompt"
                    rows={2}
                    className="textarea text-xs"
                    placeholder="e.g. Prioritize my LangGraph & FastAPI work in top bullets"
                    value={userPrompt}
                    onChange={(e) => setUserPrompt(e.target.value)}
                  />
                </div>
              </div>

              {!pausedThreadId && (
                <div className="flex items-center justify-between gap-3 py-1">
                  <span className="text-xs text-[var(--gf-text)]">
                    Pause to review generated LaTeX draft before final Groq + MCP ATS verification
                  </span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={reviewDraftBeforeVerify}
                    aria-label="Pause to review generated LaTeX draft before final Groq + MCP ATS verification"
                    onClick={() => setReviewDraftBeforeVerify((v) => !v)}
                    className={`relative inline-flex h-5 w-9 flex-shrink-0 items-center rounded-full border transition-colors ${
                      reviewDraftBeforeVerify
                        ? 'bg-[var(--gf-accent)] border-[var(--gf-accent)]'
                        : 'bg-[var(--gf-surface-soft)] border-[var(--gf-control)]'
                    }`}
                  >
                    <span
                      className={`inline-block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                        reviewDraftBeforeVerify ? 'translate-x-4' : 'translate-x-0.5'
                      }`}
                    />
                  </button>
                </div>
              )}

              <div className="flex items-center justify-between gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => setHitlData(null)}
                  className="btn-secondary text-sm"
                >
                  <ArrowLeft className="w-4 h-4" />
                  Back
                </button>
                <button
                  id="hitl-approve-generate-btn"
                  type="button"
                  onClick={handleApproveAndGenerate}
                  className="btn-primary flex-1 justify-center py-2.5 text-sm"
                >
                  <Sparkles className="w-4 h-4" />
                  Approve &amp; Generate Resume
                  <ArrowRight className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Pipeline Running */}
        {running && (() => {
          const clampedPercent = Math.max(0, Math.min(100, percent))
          const activeStep = [...steps].reverse().find((st) => st.status === 'running') || steps[steps.length - 1]
          const isRetryingBusy = Boolean(activeStep?.data?.retrying)
          const retryDelay = activeStep?.data?.delay_seconds
          const retryAttempt = activeStep?.data?.attempt
          const retryMax = activeStep?.data?.max_attempts
          return (
          <div
            data-testid="pipeline-loading-card"
            className="card bg-[var(--gf-surface)] border-[var(--gf-line)] text-[var(--gf-ink)] p-6 animate-slide-up"
          >
            {/* Progress bar */}
            <div className={steps.length > 0 ? 'mb-5' : ''}>
              <div className="flex items-start justify-between gap-3 mb-2">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Loader2 className="w-4 h-4 animate-spin text-[var(--gf-accent)] flex-shrink-0" />
                    <span className="text-sm font-semibold text-[var(--gf-brand)]">
                      Building your resume…
                    </span>
                    {isRetryingBusy && (
                      <span
                        data-testid="pipeline-retry-badge"
                        className="text-[10px] font-mono px-2 py-0.5 rounded-full border border-amber-500/40 bg-amber-500/15 text-amber-300"
                      >
                        Model busy · Backoff {String(retryDelay ?? '')}s ({String(retryAttempt ?? 1)}/{String(retryMax ?? 4)})
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-[var(--gf-muted)] mt-1 truncate">
                    {activeStep
                      ? `Stage: ${AGENT_META[activeStep.agent]?.label || activeStep.agent}`
                      : 'Connecting to AI pipeline & preparing template…'}
                  </p>
                </div>
                <div className="flex items-center gap-2 flex-shrink-0">
                  <span className="text-xs font-mono text-[var(--gf-muted)]">
                    {clampedPercent}%{elapsedSecs > 0 ? ` · ${elapsedSecs}s` : ''}
                  </span>
                  <button
                    onClick={handleCancel}
                    className="btn-ghost text-xs py-1 px-2 text-red-400 hover:text-red-300"
                  >
                    <X className="w-3 h-3" /> Cancel
                  </button>
                </div>
              </div>
              <div
                role="progressbar"
                aria-valuenow={clampedPercent}
                aria-valuemin={0}
                aria-valuemax={100}
                className="relative w-full h-2.5 rounded-full overflow-hidden bg-[var(--gf-surface-soft)] border border-[var(--gf-line)]"
              >
                <div
                  data-testid="pipeline-progress-fill"
                  className={`h-full rounded-full transition-all duration-500 ${
                    isRetryingBusy ? 'bg-amber-400' : 'bg-[var(--gf-accent)]'
                  }`}
                  style={{ width: `${clampedPercent}%` }}
                />
                {clampedPercent === 0 && (
                  <div
                    aria-hidden="true"
                    className="absolute inset-y-0 left-0 w-1/3 rounded-full bg-[var(--gf-accent)]/40 animate-pulse"
                  />
                )}
              </div>
            </div>

            {/* Steps */}
            {steps.length > 0 && (
              <div className="space-y-2">
                {steps.map((step, i) => {
                  const meta = AGENT_META[step.agent] || { label: step.agent }
                  const isLast = i === steps.length - 1
                  const status = getStepStatus(step, running, isLast)
                  return (
                    <div
                      key={i}
                      className={`flex items-start gap-3 p-3 rounded-lg border text-sm transition-all duration-300 ${stepStatusClasses(status)}`}
                    >
                      <StepStatusIcon status={status} />
                      <div className="min-w-0">
                        <span className="font-mono text-[10px] uppercase tracking-wider mr-2 text-[var(--gf-muted)]">
                          {meta.label}
                        </span>
                        <span className="text-[var(--gf-ink)]">{step.message}</span>
                        {step.data && Object.keys(step.data).length > 0 && (
                          <div className="mt-1 text-[11px] text-[var(--gf-muted)] font-mono">
                            {JSON.stringify(step.data).slice(0, 120)}
                          </div>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
          )
        })()}

        {/* Done State */}
        {done && finalData && finalData.type !== 'error' && (
          <div
            data-testid="pipeline-summary-card"
            className="card bg-[var(--gf-surface)] border-[var(--gf-line)] text-[var(--gf-ink)] p-6 animate-slide-up"
          >
            {/* Success header */}
            <div className="flex items-center gap-3 mb-6">
              <div className="w-10 h-10 rounded-full bg-emerald-500/10 border border-emerald-500/30
                              flex items-center justify-center">
                <CheckCircle2 className="w-5 h-5 text-emerald-400" />
              </div>
              <div>
                <h2 className="font-bold text-[var(--gf-brand)]">Resume Generated!</h2>
                <p className="text-[var(--gf-muted)] text-xs">
                  {finalData.iterations as number} iteration{(finalData.iterations as number) !== 1 ? 's' : ''},&nbsp;
                  {finalData.repos_used as number} GitHub repo{(finalData.repos_used as number) !== 1 ? 's' : ''} used
                  {typeof finalData.page_count === 'number' && finalData.page_count > 0
                    ? ` · ${finalData.page_count} page${finalData.page_count !== 1 ? 's' : ''}`
                    : ''}
                </p>
              </div>
              <div className="ml-auto">
                <div className={`text-2xl font-black font-mono ${
                  (finalData.review_score as number) >= 80 ? 'text-emerald-400' :
                  (finalData.review_score as number) >= 60 ? 'text-amber-400' : 'text-red-400'
                }`}>
                  {finalData.review_score as number}
                  <span className="text-xs text-[var(--gf-muted)]">/100</span>
                </div>
                <div className="text-[10px] text-[var(--gf-muted)] text-right">review score</div>
              </div>
            </div>

            {/* Completed steps summary */}
            {steps.filter((s) => s.type !== 'done').length > 0 && (
              <div className="mb-6 space-y-1.5">
                {steps.filter((s) => s.type !== 'done').map((step, i) => {
                  const status = getStepStatus(step, false, false)
                  return (
                    <div key={i} className={`flex items-center gap-2 text-xs ${
                      status === 'failed' ? 'text-red-400' :
                      status === 'skipped' ? 'text-amber-400' : 'text-emerald-400'
                    }`}>
                      <StepStatusIcon status={status} />
                      <span className="text-[var(--gf-text)]">{step.message}</span>
                    </div>
                  )
                })}
              </div>
            )}

            {/* PDF status banner */}
            {finalData.pdf_success === false && (
              <div className="flex items-center gap-2 p-3 rounded-lg bg-red-500/10 border border-red-500/30 text-xs text-red-400 mb-4">
                <AlertCircle className="w-3.5 h-3.5 flex-shrink-0" />
                PDF compile issue — clicking Download will attempt recompilation.
              </div>
            )}

            {/* Actions */}
            <div className="flex gap-3 flex-wrap">
              <button
                id="jd-download-pdf-btn"
                onClick={handleDownloadPdf}
                disabled={downloading || !savedResumeId}
                className="btn-primary flex-1 justify-center min-w-[140px]"
              >
                {downloading
                  ? <Loader2 className="w-4 h-4 animate-spin" />
                  : <Download className="w-4 h-4" />}
                {downloading ? 'Downloading…' : 'Download PDF'}
              </button>
              <button
                id="jd-view-resume-btn"
                onClick={handleViewResume}
                className="btn-secondary flex items-center gap-2"
              >
                <ExternalLink className="w-4 h-4" />
                Open in Editor
              </button>
              <button
                onClick={handleReset}
                className="btn-ghost text-sm"
              >
                Generate Another
              </button>
            </div>
          </div>
        )}

        {/* Error state */}
        {done && finalData?.type === 'error' && (
          <div className="card bg-[var(--gf-surface)] border-red-500/30 text-[var(--gf-ink)] p-6 animate-slide-up">
            <div className="flex items-center gap-3 mb-4">
              <AlertCircle className="w-5 h-5 text-red-400" />
              <h2 className="font-bold text-[var(--gf-brand)]">Pipeline Failed</h2>
            </div>
            <p className="text-[var(--gf-text)] text-sm mb-4">{finalData.message as string}</p>
            {steps.filter((step) => step.status === 'failed').map((step, index) => (
              <div key={index} className="flex items-center gap-2 text-sm text-red-400 mb-4">
                <StepStatusIcon status="failed" />
                <span>{step.message}</span>
              </div>
            ))}
            <button onClick={handleReset} className="btn-secondary">
              Try Again
            </button>
          </div>
        )}

        {/* JD preview accordion */}
        {!running && !done && !hitlData && form.jobDescription && (
          <div className="mt-4">
            <button
              type="button"
              onClick={() => setShowJd(!showJd)}
              className="btn-ghost text-xs gap-1 text-zinc-600"
            >
              <ChevronDown className={`w-3.5 h-3.5 transition-transform ${showJd ? 'rotate-180' : ''}`} />
              Preview job description
            </button>
            {showJd && (
              <div className="mt-2 card p-4 text-xs text-zinc-500 whitespace-pre-wrap leading-relaxed max-h-48 overflow-y-auto">
                {form.jobDescription}
              </div>
            )}
          </div>
        )}
        </div>
      </div>
    </main>
  )
}
