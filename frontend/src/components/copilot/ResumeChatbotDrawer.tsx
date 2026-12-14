import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Bot,
  Check,
  History,
  Loader2,
  Maximize2,
  Minimize2,
  Plus,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  copilotApi,
  extractApiErrorMessage,
  type CopilotMessageItem,
  type CopilotPatchPreview,
  type CopilotThreadSummary,
} from '@/api/client'
import { useResumeStore } from '@/store/useResumeStore'

interface ResumeChatbotDrawerProps {
  resumeId?: string | null
}

const QUICK_PROMPTS = [
  { label: 'Tailor to JD', prompt: 'Tailor my resume to my target job description and flag missing keywords.' },
  { label: 'Quantify impact', prompt: 'Suggest quantified impact improvements for my experience bullets.' },
  { label: 'Tighten wording', prompt: 'Shorten and tighten my professional summary for a backend role.' },
  { label: 'Low ATS score?', prompt: 'Why did I get a low ATS or verifier score and how do I fix it?' },
  { label: 'Fix page overflow', prompt: 'How do I fix 1-page resume overflow?' },
  { label: 'Human Prompt', prompt: 'How do I improve project descriptions using the Human Prompt?' },
]

function cleanDisplayText(text: string): string {
  if (!text) return ''
  return text
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((line) =>
      line
        .replace(/^\s*#{1,6}\s*/, '')
        .replace(/^(\s*)[*-]\s+/, '$1• ')
        .replace(/^\s*>\s*/, '')
        .replace(/[*`]/g, '')
    )
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

export default function ResumeChatbotDrawer({ resumeId }: ResumeChatbotDrawerProps) {
  const {
    resume,
    setField,
    showCopilot,
    setShowCopilot,
  } = useResumeStore()

  const activeResumeId =
    resumeId && resumeId !== 'new' ? resumeId : resume.id && resume.id !== 'new' ? resume.id : null

  const [expanded, setExpanded] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const [threads, setThreads] = useState<CopilotThreadSummary[]>([])
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null)
  const [messages, setMessages] = useState<CopilotMessageItem[]>([])
  const [loadingThread, setLoadingThread] = useState(false)
  const [sending, setSending] = useState(false)
  const [streamingStatus, setStreamingStatus] = useState('')
  const [streamingText, setStreamingText] = useState('')
  const [input, setInput] = useState('')

  const bottomRef = useRef<HTMLDivElement>(null)
  const loadedKeyRef = useRef<string>('')

  const scrollToBottom = () => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }

  useEffect(() => {
    if (showCopilot) {
      scrollToBottom()
    }
  }, [messages, streamingText, showCopilot])

  const loadThreadsAndLatest = useCallback(async () => {
    const scopeKey = activeResumeId || 'workspace'
    if (loadedKeyRef.current === scopeKey && threads.length > 0) return
    loadedKeyRef.current = scopeKey
    setLoadingThread(true)
    try {
      const { data: threadList } = await copilotApi.listThreads(activeResumeId)
      setThreads(threadList)
      if (threadList.length > 0) {
        const latest = threadList[0]
        setActiveThreadId(latest.thread_id)
        const { data: detail } = await copilotApi.getThread(latest.thread_id)
        setMessages(detail.messages || [])
      } else {
        setActiveThreadId(null)
        setMessages([])
      }
    } catch {
      // Non-fatal in isolated tests or offline states
    } finally {
      setLoadingThread(false)
    }
  }, [activeResumeId, threads.length])

  useEffect(() => {
    if (showCopilot) {
      void loadThreadsAndLatest()
    }
  }, [showCopilot, loadThreadsAndLatest])

  // Reset loaded key when switching to a different resume in the editor
  useEffect(() => {
    const nextKey = activeResumeId || 'workspace'
    if (loadedKeyRef.current && loadedKeyRef.current !== nextKey) {
      loadedKeyRef.current = ''
      setActiveThreadId(null)
      setMessages([])
      if (showCopilot) {
        void loadThreadsAndLatest()
      }
    }
  }, [activeResumeId, showCopilot, loadThreadsAndLatest])

  const selectThread = async (threadId: string) => {
    setLoadingThread(true)
    setShowHistory(false)
    try {
      const { data } = await copilotApi.getThread(threadId)
      setActiveThreadId(data.thread_id)
      setMessages(data.messages || [])
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Failed to load chat history.'))
    } finally {
      setLoadingThread(false)
    }
  }

  const startNewChat = () => {
    setActiveThreadId(null)
    setMessages([])
    setShowHistory(false)
  }

  const deleteThread = async (threadId: string, e: React.MouseEvent) => {
    e.stopPropagation()
    try {
      await copilotApi.deleteThread(threadId)
      setThreads((prev) => prev.filter((t) => t.thread_id !== threadId))
      if (activeThreadId === threadId) {
        setActiveThreadId(null)
        setMessages([])
      }
      toast.success('Conversation deleted')
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Could not delete conversation.'))
    }
  }

  const buildResumeSnapshot = () => ({
    job_role: resume.job_role,
    company: resume.company,
    job_description: resume.job_description,
    template_key: resume.template_key,
    full_name: resume.full_name,
    location: resume.location,
    professional_summary: resume.professional_summary,
    skills: resume.skills,
    languages: resume.languages,
    experience: resume.experience,
    education: resume.education,
    projects: resume.projects,
    certifications: resume.certifications,
    achievements: resume.achievements,
    featured_posts: resume.featured_posts,
    latex_output: resume.latex_output,
  })

  const sendMessage = async (textOverride?: string) => {
    const trimmed = (textOverride ?? input).trim()
    if (!trimmed || sending) return

    if (!textOverride) setInput('')
    setSending(true)
    setStreamingStatus('Connecting to Copilot…')
    setStreamingText('')

    const optimisticUser: CopilotMessageItem = {
      id: `local-${Date.now()}`,
      role: 'user',
      content: trimmed,
      created_at: new Date().toISOString(),
    }
    setMessages((prev) => [...prev, optimisticUser])

    try {
      const result = await copilotApi.chatStream(
        {
          message: trimmed,
          thread_id: activeThreadId,
          resume_id: activeResumeId,
          job_description: resume.job_description || undefined,
          resume_snapshot: buildResumeSnapshot(),
        },
        (evt) => {
          if (evt.type === 'status' && typeof evt.message === 'string') {
            setStreamingStatus(evt.message)
          } else if (evt.type === 'delta' && typeof evt.delta === 'string') {
            setStreamingStatus('')
            setStreamingText((prev) => prev + evt.delta)
          }
        }
      )

      const assistantMsg: CopilotMessageItem = {
        id: result.message_id || `ai-${Date.now()}`,
        role: 'assistant',
        content: result.reply,
        created_at: result.created_at || new Date().toISOString(),
        model_used: result.model_used,
        fallback_used: result.fallback_used,
        blocked: result.blocked,
        patches: result.patches || [],
      }
      setMessages((prev) => [...prev, assistantMsg])
      setActiveThreadId(result.thread_id)

      const { data: refreshedThreads } = await copilotApi.listThreads(activeResumeId)
      setThreads(refreshedThreads)
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Copilot could not respond.'))
      setMessages((prev) => prev.filter((m) => m.id !== optimisticUser.id))
      if (!textOverride) setInput(trimmed)
    } finally {
      setSending(false)
      setStreamingStatus('')
      setStreamingText('')
    }
  }

  const updateLocalPatchStatus = (patchId: string, status: 'applied' | 'dismissed') => {
    setMessages((prev) =>
      prev.map((m) => ({
        ...m,
        patches: (m.patches || []).map((p) => (p.id === patchId ? { ...p, status } : p)),
      }))
    )
  }

  const applyPatchToEditor = async (patch: CopilotPatchPreview) => {
    const data = patch.patch_data || {}
    if (patch.section === 'professional_summary' && typeof data.professional_summary === 'string') {
      setField('professional_summary', data.professional_summary)
    } else if (patch.section === 'skills' && Array.isArray(data.skills)) {
      setField('skills', data.skills.map(String))
    } else if (
      (patch.section === 'experience' ||
        patch.section === 'projects' ||
        patch.section === 'education' ||
        patch.section === 'achievements' ||
        patch.section === 'certifications') &&
      typeof data.entry === 'object' &&
      data.entry !== null
    ) {
      const currentList = [...(resume[patch.section] as unknown[])]
      const idx = typeof data.index === 'number' ? data.index : 0
      if (idx >= 0 && idx < currentList.length) {
        currentList[idx] = { ...(currentList[idx] as object), ...(data.entry as object) }
      } else {
        currentList.push(data.entry)
      }
      setField(patch.section, currentList as never)
    } else if (Array.isArray(data.entries)) {
      setField(patch.section, data.entries as never)
    }

    updateLocalPatchStatus(patch.id, 'applied')
    if (activeThreadId) {
      void copilotApi.updatePatchStatus(activeThreadId, patch.id, 'applied').catch(() => {})
    }
    toast.success(`Applied "${patch.title}" to your resume`)
  }

  const dismissPatch = (patch: CopilotPatchPreview) => {
    updateLocalPatchStatus(patch.id, 'dismissed')
    if (activeThreadId) {
      void copilotApi.updatePatchStatus(activeThreadId, patch.id, 'dismissed').catch(() => {})
    }
  }

  if (!showCopilot) {
    return (
      <button
        id="copilot-launcher-btn"
        type="button"
        onClick={() => setShowCopilot(true)}
        aria-label="Open AI Resume Copilot"
        className="fixed bottom-4 right-4 z-40 inline-flex items-center gap-2 px-3.5 py-2.5 rounded-full bg-[var(--gf-accent)] text-white shadow-lg hover:brightness-110 transition-all text-xs font-semibold"
      >
        <Sparkles className="w-4 h-4" />
        <span className="hidden xs:inline sm:inline">AI Copilot</span>
      </button>
    )
  }

  return (
    <aside
      aria-label="AI Resume Copilot"
      className={`fixed z-50 flex flex-col border border-[var(--gf-line)] bg-[var(--gf-surface)] text-[var(--gf-ink)] shadow-2xl overflow-hidden transition-all ${
        expanded
          ? 'inset-2 sm:inset-auto sm:bottom-4 sm:right-4 sm:w-[520px] sm:h-[640px] rounded-2xl'
          : 'inset-x-2 bottom-2 h-[78dvh] sm:inset-auto sm:bottom-4 sm:right-4 sm:w-[400px] sm:h-[540px] max-h-[84dvh] rounded-2xl'
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-[var(--gf-line)] bg-[var(--gf-paper)] shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <div className="w-7 h-7 rounded-lg bg-[var(--gf-accent)]/15 text-[var(--gf-accent)] flex items-center justify-center shrink-0">
            <Bot className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="text-xs font-bold text-[var(--gf-brand)] truncate">
              AI Resume Copilot
            </div>
            <div className="text-[10px] text-[var(--gf-muted)] truncate">
              {activeResumeId ? 'Scoped to active resume' : 'Profile & JD Assistant'}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => setShowHistory((s) => !s)}
            aria-label="Conversation history"
            title="Past chats"
            className={`btn-ghost w-7 h-7 p-0 justify-center ${
              showHistory ? 'bg-[var(--gf-hover)] text-[var(--gf-brand)]' : ''
            }`}
          >
            <History className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={startNewChat}
            aria-label="New chat"
            title="New chat"
            className="btn-ghost w-7 h-7 p-0 justify-center"
          >
            <Plus className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            aria-label={expanded ? 'Compact chat' : 'Expand chat'}
            className="hidden sm:inline-flex btn-ghost w-7 h-7 p-0 justify-center"
          >
            {expanded ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
          </button>
          <button
            type="button"
            onClick={() => setShowCopilot(false)}
            aria-label="Close AI Resume Copilot"
            className="btn-ghost w-7 h-7 p-0 justify-center"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Persistent Thread History Panel */}
      {showHistory && (
        <div className="border-b border-[var(--gf-line)] bg-[var(--gf-surface-soft)] max-h-48 overflow-y-auto p-2 space-y-1 shrink-0">
          <div className="flex items-center justify-between px-2 py-1">
            <span className="text-[10px] font-mono uppercase tracking-wider text-[var(--gf-muted)]">
              Saved Conversations ({threads.length})
            </span>
          </div>
          {threads.length === 0 ? (
            <p className="text-xs text-[var(--gf-muted)] px-2 py-2">
              No saved chats yet. Your messages persist across sessions automatically.
            </p>
          ) : (
            threads.map((t) => (
              <div
                key={t.thread_id}
                role="button"
                tabIndex={0}
                onClick={() => void selectThread(t.thread_id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void selectThread(t.thread_id)
                }}
                className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs cursor-pointer transition-colors ${
                  activeThreadId === t.thread_id
                    ? 'bg-[var(--gf-accent)]/15 text-[var(--gf-brand)]'
                    : 'hover:bg-[var(--gf-hover)] text-[var(--gf-text)]'
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="font-medium truncate">{t.title}</div>
                  <div className="text-[10px] text-[var(--gf-muted)]">
                    {t.message_count} messages
                  </div>
                </div>
                <button
                  type="button"
                  aria-label={`Delete chat ${t.title}`}
                  onClick={(e) => void deleteThread(t.thread_id, e)}
                  className="text-[var(--gf-muted)] hover:text-red-400 p-1"
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            ))
          )}
        </div>
      )}

      {/* Messages area */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {loadingThread ? (
          <div className="flex items-center justify-center h-full text-xs text-[var(--gf-muted)] gap-2">
            <Loader2 className="w-4 h-4 animate-spin" />
            Restoring conversation history…
          </div>
        ) : messages.length === 0 && !sending ? (
          <div className="space-y-3 py-2">
            <div className="rounded-xl border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] p-3 text-xs text-[var(--gf-text)] leading-relaxed">
              <p className="font-semibold text-[var(--gf-brand)] mb-1">
                How can I help with your resume?
              </p>
              <p>
                Ask me to tailor bullets to a JD, shorten your summary, flag missing skills,
                or troubleshoot low ATS scores, page overflow, and the HITL Human Prompt.
                Your chat history stays saved across visits.
              </p>
            </div>
          </div>
        ) : (
          messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex flex-col gap-2 ${
                msg.role === 'user' ? 'items-end' : 'items-start'
              }`}
            >
              <div
                className={`max-w-[90%] rounded-xl px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap ${
                  msg.role === 'user'
                    ? 'bg-[var(--gf-accent)] text-white'
                    : msg.blocked
                      ? 'border border-amber-500/30 bg-amber-500/10 text-[var(--gf-ink)]'
                      : 'border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] text-[var(--gf-ink)]'
                }`}
              >
                {msg.blocked && (
                  <div className="flex items-center gap-1 text-[10px] font-semibold text-amber-400 mb-1">
                    <ShieldAlert className="w-3 h-3" /> Guardrail Notice
                  </div>
                )}
                {msg.role === 'assistant' ? cleanDisplayText(msg.content) : msg.content}
                {msg.role === 'assistant' && msg.model_used && !msg.blocked && (
                  <div className="mt-1.5 text-[10px] font-mono text-[var(--gf-muted)]">
                    {msg.model_used}
                    {msg.fallback_used ? ' · fallback' : ''}
                  </div>
                )}
              </div>

              {/* Structured Patch Previews (Apply / Dismiss) */}
              {(msg.patches || []).map((patch) => (
                <div
                  key={patch.id}
                  className="w-full rounded-xl border border-[var(--gf-line)] bg-[var(--gf-paper)] p-3 text-xs space-y-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--gf-brand)] truncate">
                      {patch.title}
                    </span>
                    <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-[var(--gf-surface-soft)] border border-[var(--gf-line)] text-[var(--gf-muted)] shrink-0">
                      {patch.section}
                    </span>
                  </div>
                  {patch.summary && (
                    <p className="text-[11px] text-[var(--gf-muted)]">{patch.summary}</p>
                  )}
                  {patch.before && (
                    <div className="rounded-md bg-red-500/10 border border-red-500/20 p-2 text-[11px] text-red-300 line-clamp-3">
                      − {patch.before}
                    </div>
                  )}
                  {patch.after && (
                    <div className="rounded-md bg-emerald-500/10 border border-emerald-500/20 p-2 text-[11px] text-emerald-300">
                      + {patch.after}
                    </div>
                  )}
                  <div className="flex items-center gap-2 pt-1">
                    {patch.status === 'pending' ? (
                      <>
                        <button
                          type="button"
                          onClick={() => void applyPatchToEditor(patch)}
                          className="btn-primary text-[11px] py-1 px-2.5"
                        >
                          <Check className="w-3 h-3" /> Apply
                        </button>
                        <button
                          type="button"
                          onClick={() => dismissPatch(patch)}
                          className="btn-ghost text-[11px] py-1 px-2.5"
                        >
                          Dismiss
                        </button>
                      </>
                    ) : (
                      <span
                        className={`text-[11px] font-mono ${
                          patch.status === 'applied' ? 'text-emerald-400' : 'text-[var(--gf-muted)]'
                        }`}
                      >
                        {patch.status === 'applied' ? '✓ Applied to resume' : 'Dismissed'}
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ))
        )}

        {sending && (
          <div className="flex flex-col items-start gap-1">
            <div className="max-w-[90%] rounded-xl border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap">
              {streamingText ? (
                cleanDisplayText(streamingText)
              ) : (
                <span className="inline-flex items-center gap-1.5 text-[var(--gf-muted)]">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  {streamingStatus || 'Thinking…'}
                </span>
              )}
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Quick prompt chips */}
      <div className="px-3 py-1.5 border-t border-[var(--gf-line)] bg-[var(--gf-paper)] flex gap-1.5 overflow-x-auto shrink-0">
        {QUICK_PROMPTS.map((qp) => (
          <button
            key={qp.label}
            type="button"
            disabled={sending}
            onClick={() => void sendMessage(qp.prompt)}
            className="text-[11px] px-2.5 py-1 rounded-full border border-[var(--gf-line)] bg-[var(--gf-surface)] hover:bg-[var(--gf-hover)] text-[var(--gf-text)] whitespace-nowrap shrink-0 transition-colors disabled:opacity-50"
          >
            {qp.label}
          </button>
        ))}
      </div>

      {/* Composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void sendMessage()
        }}
        className="p-2.5 border-t border-[var(--gf-line)] bg-[var(--gf-paper)] flex items-center gap-2 shrink-0"
      >
        <input
          aria-label="Ask AI Resume Copilot"
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={sending}
          placeholder="Ask about JD tailoring, bullets, ATS…"
          className="input text-xs py-2 flex-1 min-w-0"
        />
        <button
          type="submit"
          aria-label="Send message"
          disabled={sending || !input.trim()}
          className="btn-primary p-2 shrink-0 disabled:opacity-40"
        >
          {sending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
        </button>
      </form>
    </aside>
  )
}
