import { useEffect, useState, useCallback } from 'react'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import { Save, Download, Loader2, Bot, Layers, ChevronLeft, FileText, Code, MessageSquareText } from 'lucide-react'
import toast from 'react-hot-toast'
import { resumeApi, profileApi } from '@/api/client'
import { useResumeStore } from '@/store/useResumeStore'
import FormEditor from '@/components/editor/FormEditor'
import AIAgentPanel from '@/components/editor/AIAgentPanel'
import ResumePreview from '@/components/preview/ResumePreview'
import TemplateSwitcher from '@/components/editor/TemplateSwitcher'

export default function Editor() {
  const { id } = useParams<{ id?: string }>()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const {
    resume, setResume, isDirty, markClean,
    showAgentPanel, toggleAgentPanel, showCopilot, toggleCopilot,
    activeTemplate: _activeTemplate, setActiveTemplate,
  } = useResumeStore()

  const [loading, setLoading]       = useState(false)
  const [saving, setSaving]         = useState(false)
  const [generating, setGenerating] = useState(false)
  const [pipelineLog, setPipelineLog] = useState<string[]>([])
  const [zoom, setZoom]             = useState(85)
  const [pdfUrl, setPdfUrl]         = useState<string | null>(null)
  const [pdfLoading, setPdfLoading] = useState(false)
  const [showLatex, setShowLatex]   = useState(false)

  // Load existing resume + profile on mount
  useEffect(() => {
    const init = async () => {
      setLoading(true)
      try {
        const { data: profile } = await profileApi.get()
        setResume({
          full_name: profile.full_name || '',
          email: profile.email || '',
          phone: profile.phone || '',
          location: profile.location || '',
          linkedin: profile.linkedin || '',
          github: profile.github || '',
          linkedin_username: profile.linkedin_username || '',
          github_username: profile.github_username || '',
          leetcode: profile.leetcode || '',
          codeforces: profile.codeforces || '',
          portfolio: profile.portfolio || '',
          kaggle: profile.kaggle || '',
          twitter: profile.twitter || '',
          custom_links: profile.custom_links || [],
          professional_summary: profile.professional_summary || '',
          experience: profile.experience || [],
          education: profile.education || [],
          projects: profile.projects || [],
          certifications: profile.certifications || [],
          achievements: profile.achievements || [],
          featured_posts: profile.featured_posts || [],
          skills: profile.skills || [],
          languages: profile.languages || [],
        })
      } catch {
        toast.error('Failed to load your profile details.')
      }

      if (id && id !== 'new') {
        try {
          const { data: resumeDoc } = await resumeApi.get(id)
          setResume({
            id: resumeDoc._id || id,
            title: resumeDoc.title || '',
            job_role: resumeDoc.job_role || '',
            company: resumeDoc.company || '',
            job_description: resumeDoc.job_description || '',
            template_key: resumeDoc.template_key || 'executive',
            latex_output: resumeDoc.latex_output || '',
            verified: resumeDoc.verified || false,
            verification_score: resumeDoc.verification_score || 0,
            ats_score: resumeDoc.ats_score || 0,
            jd_match_score: resumeDoc.jd_match_score || 0,
            has_pdf: resumeDoc.has_pdf || false,
          })
          setActiveTemplate(resumeDoc.template_key || 'executive')
        } catch (err: unknown) {
          const detail = (err as { response?: { data?: { detail?: string } } }).response?.data?.detail
          toast.error(detail || 'Failed to load the saved resume.')
        }
      } else {
        const requestedTpl = searchParams.get('template')?.trim()
        if (requestedTpl) {
          setActiveTemplate(requestedTpl)
        }
      }
      markClean()
      setLoading(false)
    }
    init()
  }, [id])

  // Load PDF blob URL when we have a resume with latex output
  const loadPdf = useCallback(async (resumeId: string) => {
    if (!resumeId) return
    setPdfLoading(true)
    try {
      const resp = await resumeApi.exportPdf(resumeId)
      const blob = new Blob([resp.data], { type: 'application/pdf' })
      const url  = URL.createObjectURL(blob)
      setPdfUrl(prev => { if (prev) URL.revokeObjectURL(prev); return url })
    } catch {
      setPdfUrl(null)
    } finally {
      setPdfLoading(false)
    }
  }, [])

  // Auto-load PDF when resume id becomes available and has latex
  useEffect(() => {
    if (resume.id && resume.latex_output) {
      loadPdf(resume.id)
    }
    // cleanup on unmount
    return () => { if (pdfUrl) URL.revokeObjectURL(pdfUrl) }
  }, [resume.id, resume.latex_output])

  const handleSave = async () => {
    setSaving(true)
    try {
      // Save profile
      await profileApi.update({
        full_name: resume.full_name, email: resume.email, phone: resume.phone,
        location: resume.location,
        linkedin: resume.linkedin || (resume.linkedin_username
          ? `https://www.linkedin.com/in/${resume.linkedin_username.trim().replace(/^@/, '')}`
          : ''),
        github: resume.github || (resume.github_username
          ? `https://github.com/${resume.github_username.trim().replace(/^@/, '')}`
          : ''),
        linkedin_username: resume.linkedin_username, github_username: resume.github_username,
        leetcode: resume.leetcode, codeforces: resume.codeforces, portfolio: resume.portfolio,
        kaggle: resume.kaggle, twitter: resume.twitter, custom_links: resume.custom_links,
        professional_summary: resume.professional_summary,
        experience: resume.experience, education: resume.education,
        projects: resume.projects, certifications: resume.certifications,
        achievements: resume.achievements, featured_posts: resume.featured_posts,
        skills: resume.skills, languages: resume.languages,
      })
      markClean()
      toast.success('Profile saved')
    } catch {
      toast.error('Failed to save')
    } finally {
      setSaving(false)
    }
  }

  const handleGenerate = async () => {
    if (!resume.job_role || !resume.company || !resume.job_description) {
      toast.error('Fill in Job Role, Company and Job Description first.')
      return
    }
    setGenerating(true)
    setPipelineLog([])
    try {
      const log = (msg: string) => setPipelineLog((prev) => [...prev, `${new Date().toLocaleTimeString()} — ${msg}`])
      log('🚀 Starting multi-agent pipeline…')
      log('🎨 Selecting template…')

      const { data } = await resumeApi.create({
        job_role: resume.job_role,
        company: resume.company,
        job_description: resume.job_description,
        template_key: resume.template_key,
      })

      log('✍️ Agent 1 generating resume…')
      log('🔍 Agent 2 verifying output…')
      log('✨ LLM 3 polishing and compiling PDF…')

      setResume({
        id: data._id || data.id,
        latex_output: data.latex_output || '',
        verified: data.verified,
        verification_score: data.verification_score,
        ats_score: data.ats_score,
        jd_match_score: data.jd_match_score,
        has_pdf: data.has_pdf || !!data.pdf_base64,
      })
      markClean()
      log('✅ Done! Resume ready.')
      toast.success(`Resume generated! ATS Score: ${data.ats_score ?? data.verification_score ?? '—'}/100`)

      if (data._id && id === 'new') {
        navigate(`/editor/${data._id}`, { replace: true })
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Pipeline failed. Check API keys.')
    } finally {
      setGenerating(false)
    }
  }

  const handleExportPdf = async () => {
    if (!resume.id) { toast.error('Generate a resume first.'); return }
    try {
      const resp = await resumeApi.exportPdf(resume.id)
      const blob = new Blob([resp.data], { type: 'application/pdf' })
      const url  = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href     = url
      link.download = `resume_${(resume.job_role || 'download').replace(/\s/g, '_')}.pdf`
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      toast.success('PDF downloaded!')
    } catch {
      toast.error('PDF export failed.')
    }
  }

  // Determine which preview mode to use
  const hasLatex = Boolean(resume.latex_output)

  if (loading) {
    return (
      <div className="app-page flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <Loader2 className="w-8 h-8 animate-spin text-zinc-500" />
          <p className="text-zinc-500 text-sm">Loading editor…</p>
        </div>
      </div>
    )
  }

  return (
    <main className="app-editor flex flex-col">
      {/* Editor toolbar */}
      <div className="editor-toolbar border-b px-4 py-2 flex items-center gap-2">
        <button onClick={() => navigate('/dashboard')} className="btn-ghost text-xs">
          <ChevronLeft className="w-3.5 h-3.5" /> Dashboard
        </button>
        <div className="flex-1" />

        {isDirty && <span className="text-xs text-amber-400 font-mono">● unsaved</span>}

        <button onClick={toggleCopilot} className={`btn-ghost text-xs ${showCopilot ? 'text-[var(--gf-accent)] bg-white/5' : ''}`}>
          <MessageSquareText className="w-3.5 h-3.5" /> AI Copilot
        </button>
        <button onClick={toggleAgentPanel} className={`btn-ghost text-xs ${showAgentPanel ? 'text-white bg-white/5' : ''}`}>
          <Bot className="w-3.5 h-3.5" /> AI Studio
        </button>
        <button onClick={handleSave} disabled={saving} className="btn-ghost text-xs">
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
          {saving ? 'Saving…' : 'Save Profile'}
        </button>
        <button
          id="generate-btn"
          onClick={handleGenerate}
          disabled={generating}
          className="btn-primary text-xs py-2 px-3"
        >
          {generating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Layers className="w-3.5 h-3.5" />}
          {generating ? 'Generating…' : 'Generate Resume'}
        </button>
        <button onClick={handleExportPdf} className="btn-secondary text-xs py-2 px-3">
          <Download className="w-3.5 h-3.5" /> Download PDF
        </button>
      </div>

      {/* Main split layout */}
      <div className="editor-panels flex flex-1 overflow-hidden">
        {/* LEFT: Form Editor (45%) */}
        <div className="editor-form-panel w-[45%] min-w-0 border-r overflow-y-auto flex flex-col">
          {showAgentPanel
            ? <AIAgentPanel onClose={toggleAgentPanel} pipelineLog={pipelineLog} />
            : <FormEditor />
          }
        </div>

        {/* RIGHT: Preview (55%) */}
        <div className="editor-preview-panel flex-1 overflow-auto flex flex-col">
          {/* Preview toolbar */}
          <div className="editor-preview-toolbar sticky top-0 z-10 border-b glass px-4 py-2 flex items-center gap-3">
            {hasLatex ? (
              <div className="flex items-center gap-1 bg-white/5 rounded-lg p-0.5">
                <button
                  onClick={() => setShowLatex(false)}
                  className={`flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-md transition-colors ${
                    !showLatex ? 'bg-white text-[#09090B] font-medium' : 'text-zinc-400 hover:text-white'
                  }`}
                >
                  <FileText className="w-3 h-3" /> PDF Preview
                </button>
                <button
                  onClick={() => setShowLatex(true)}
                  className={`flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-md transition-colors ${
                    showLatex ? 'bg-white text-[#09090B] font-medium' : 'text-zinc-400 hover:text-white'
                  }`}
                >
                  <Code className="w-3 h-3" /> LaTeX Source
                </button>
              </div>
            ) : (
              <TemplateSwitcher />
            )}
            <div className="flex-1" />
            {!hasLatex && (
              <div className="flex items-center gap-2">
                <span className="text-xs text-zinc-500 font-mono">Zoom</span>
                {[75, 85, 100].map((z) => (
                  <button
                    key={z}
                    onClick={() => setZoom(z)}
                    className={`text-xs font-mono px-2 py-1 rounded transition-colors ${
                      zoom === z ? 'bg-white text-[#09090B]' : 'text-zinc-500 hover:text-white'
                    }`}
                  >
                    {z}%
                  </button>
                ))}
              </div>
            )}
            {hasLatex && pdfUrl && (
              <button
                onClick={() => loadPdf(resume.id!)}
                disabled={pdfLoading}
                className="btn-ghost text-xs"
              >
                {pdfLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : '↺'} Refresh
              </button>
            )}
          </div>

          {/* Content area */}
          {hasLatex ? (
            showLatex ? (
              /* LaTeX Source viewer */
              <div className="flex-1 overflow-auto p-4">
                <pre className="text-[11px] text-emerald-300 font-mono whitespace-pre-wrap leading-relaxed bg-zinc-900 rounded-xl p-6 min-h-full">
                  {resume.latex_output}
                </pre>
              </div>
            ) : (
              /* PDF iframe preview */
              <div className="flex-1 flex flex-col items-center justify-center">
                {pdfLoading && (
                  <div className="flex flex-col items-center gap-3 text-zinc-500">
                    <Loader2 className="w-8 h-8 animate-spin" />
                    <p className="text-sm">Compiling PDF…</p>
                  </div>
                )}
                {!pdfLoading && pdfUrl && (
                  <iframe
                    src={pdfUrl}
                    className="w-full h-full border-0"
                    title="Resume PDF Preview"
                  />
                )}
                {!pdfLoading && !pdfUrl && (
                  <div className="flex flex-col items-center gap-4 text-zinc-500 p-8">
                    <FileText className="w-12 h-12 opacity-30" />
                    <p className="text-sm text-center max-w-xs">
                      PDF preview unavailable — the online LaTeX compiler may be busy.
                    </p>
                    <button
                      onClick={() => resume.id && loadPdf(resume.id)}
                      className="btn-secondary text-xs"
                    >
                      Try Again
                    </button>
                    <button
                      onClick={() => setShowLatex(true)}
                      className="btn-ghost text-xs"
                    >
                      <Code className="w-3 h-3" /> View LaTeX Source
                    </button>
                  </div>
                )}
              </div>
            )
          ) : (
            /* Standard template preview */
            <div className="flex-1 p-8 flex items-start justify-center">
              <div style={{ transform: `scale(${zoom / 100})`, transformOrigin: 'top center' }}
                   className="w-[210mm] transition-transform duration-200">
                <ResumePreview />
              </div>
            </div>
          )}
        </div>
      </div>
    </main>
  )
}
