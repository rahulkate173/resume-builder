import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  Check,
  ClipboardPaste,
  Code2,
  Copy,
  Download,
  ExternalLink,
  Eye,
  FilePlus2,
  FileText,
  Image as ImageIcon,
  KeyRound,
  Loader2,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  extractApiErrorMessage,
  templatesApi,
  type TemplateCatalogItem,
  type TemplateDetailResponse,
} from '@/api/client'
import { registerCustomTemplates, unregisterCustomTemplate } from '@/data/templates'

type InputMode = 'screenshot' | 'pdf' | 'text'
type InspectorTab = 'image' | 'pdf' | 'latex'

export default function YourTemplatesPage() {
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [inputMode, setInputMode] = useState<InputMode>('screenshot')
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [localImagePreview, setLocalImagePreview] = useState<string | null>(null)
  const [pastedText, setPastedText] = useState('')
  const [templateName, setTemplateName] = useState('')
  const [styleNotes, setStyleNotes] = useState('')
  const [dragging, setDragging] = useState(false)
  const [generating, setGenerating] = useState(false)

  const [templates, setTemplates] = useState<TemplateCatalogItem[]>([])
  const [loadingList, setLoadingList] = useState(true)

  const [activeKey, setActiveKey] = useState<string | null>(null)
  const [activeDetail, setActiveDetail] = useState<TemplateDetailResponse | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('image')
  const [zoomed, setZoomed] = useState(false)

  const [latexDraft, setLatexDraft] = useState('')
  const [savingLatex, setSavingLatex] = useState(false)
  const [copiedLatex, setCopiedLatex] = useState(false)

  const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null)
  const [pdfLoading, setPdfLoading] = useState(false)
  const [pdfError, setPdfError] = useState<string | null>(null)

  const loadCustomTemplates = useCallback(async () => {
    setLoadingList(true)
    try {
      const { data } = await templatesApi.listCustom()
      const items = data.templates || []
      setTemplates(items)
      registerCustomTemplates(items)
      setActiveKey((prev) => {
        if (prev && items.some((t) => t.key === prev)) return prev
        return items[0]?.key ?? null
      })
    } catch {
      // ignore initial offline failures
    } finally {
      setLoadingList(false)
    }
  }, [])

  useEffect(() => {
    void loadCustomTemplates()
  }, [loadCustomTemplates])

  // Cleanup local image preview object URL
  useEffect(() => {
    return () => {
      if (localImagePreview) URL.revokeObjectURL(localImagePreview)
    }
  }, [localImagePreview])

  // Fetch active template LaTeX detail when selection changes
  useEffect(() => {
    if (!activeKey) {
      setActiveDetail(null)
      setLatexDraft('')
      return
    }
    let cancelled = false
    setLoadingDetail(true)
    templatesApi
      .getCustom(activeKey)
      .then(({ data }) => {
        if (cancelled) return
        setActiveDetail(data)
        setLatexDraft(data.latex_source || '')
      })
      .catch(() => {
        if (!cancelled) setActiveDetail(null)
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false)
      })
    return () => {
      cancelled = true
    }
  }, [activeKey])

  // Load PDF preview blob when PDF tab is opened
  useEffect(() => {
    if (inspectorTab !== 'pdf' || !activeKey) return
    let cancelled = false
    let createdUrl: string | null = null
    setPdfLoading(true)
    setPdfError(null)
    templatesApi
      .fetchCustomPdfBlobUrl(activeKey)
      .then((url) => {
        if (cancelled) {
          URL.revokeObjectURL(url)
          return
        }
        createdUrl = url
        setPdfBlobUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev)
          return url
        })
      })
      .catch((err) => {
        if (cancelled) return
        setPdfError(extractApiErrorMessage(err, 'PDF preview could not be compiled yet.'))
      })
      .finally(() => {
        if (!cancelled) setPdfLoading(false)
      })

    return () => {
      cancelled = true
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [inspectorTab, activeKey])

  const handlePickedFile = useCallback((file: File) => {
    if (file.size > 8 * 1024 * 1024) {
      toast.error('File is too large (max 8 MB).')
      return
    }
    const isPdf = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')
    const isImage =
      file.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(file.name)
    const isText =
      file.type.startsWith('text/') || /\.(txt|tex|md|html)$/i.test(file.name)

    if (!isPdf && !isImage && !isText) {
      toast.error('Upload a PNG/JPG/WEBP screenshot, PDF, or text/LaTeX file.')
      return
    }

    if (isText) {
      file.text().then((txt) => {
        setInputMode('text')
        setSelectedFile(null)
        setLocalImagePreview(null)
        setPastedText(txt)
      })
      return
    }

    setSelectedFile(file)
    if (isPdf) {
      setInputMode('pdf')
      setLocalImagePreview(null)
    } else {
      setInputMode('screenshot')
      const url = URL.createObjectURL(file)
      setLocalImagePreview((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return url
      })
    }
  }, [])

  // Support Ctrl+V pasting screenshots directly on this page
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items
      if (!items) return
      for (const item of Array.from(items)) {
        if (item.type.startsWith('image/')) {
          const blob = item.getAsFile()
          if (blob) {
            e.preventDefault()
            const ext = item.type.split('/')[1] || 'png'
            const pastedFile = new File([blob], `pasted-resume.${ext}`, { type: item.type })
            handlePickedFile(pastedFile)
            toast.success('Screenshot pasted from clipboard!')
            break
          }
        }
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [handlePickedFile])

  const handleGenerate = async (e: React.FormEvent) => {
    e.preventDefault()
    if ((inputMode === 'screenshot' || inputMode === 'pdf') && !selectedFile && !pastedText.trim()) {
      toast.error(
        inputMode === 'screenshot'
          ? 'Upload or Ctrl+V paste a resume screenshot first.'
          : 'Upload a sample resume PDF first.'
      )
      return
    }
    if (inputMode === 'text' && !pastedText.trim()) {
      toast.error('Paste copied resume text, HTML, or LaTeX first.')
      return
    }

    setGenerating(true)
    try {
      const { data } = await templatesApi.generateCustom({
        file: inputMode === 'text' ? null : selectedFile,
        pastedText: pastedText.trim(),
        name: templateName.trim(),
        styleNotes: styleNotes.trim(),
        compilePreview: true,
      })

      registerCustomTemplates([data])
      setTemplates((prev) => [data, ...prev.filter((t) => t.key !== data.key)])
      setActiveKey(data.key)
      setActiveDetail(data)
      setLatexDraft(data.latex_source || '')
      setInspectorTab('image')
      setPdfBlobUrl(null)
      setSelectedFile(null)
      setLocalImagePreview(null)
      setPastedText('')
      setTemplateName('')
      setStyleNotes('')

      if (data.compiled_ok) {
        toast.success(`"${data.name}" generated and compiled cleanly!`)
      } else {
        toast.success(`"${data.name}" LaTeX created! Review source or retry PDF preview.`)
      }
    } catch (err) {
      toast.error(extractApiErrorMessage(err, 'Could not generate template with Groq.'))
    } finally {
      setGenerating(false)
    }
  }

  const handleSaveAndRecompile = async () => {
    if (!activeDetail) return
    setSavingLatex(true)
    try {
      const { data } = await templatesApi.updateCustom(activeDetail.key, {
        latex_source: latexDraft,
        recompile_preview: true,
      })
      registerCustomTemplates([data])
      setTemplates((prev) => prev.map((item) => (item.key === data.key ? data : item)))
      setActiveDetail(data)
      setPdfBlobUrl(null)
      if (data.compiled_ok) {
        toast.success('LaTeX saved and PDF preview updated!')
      } else {
        toast.error(data.compile_error || 'Saved LaTeX, but compilation had warnings.')
      }
    } catch (err) {
      toast.error(extractApiErrorMessage(err, 'Failed to save LaTeX changes.'))
    } finally {
      setSavingLatex(false)
    }
  }

  const handleDelete = async (key: string, name: string) => {
    try {
      await templatesApi.deleteCustom(key)
      unregisterCustomTemplate(key)
      setTemplates((prev) => {
        const remaining = prev.filter((t) => t.key !== key)
        if (activeKey === key) {
          setActiveKey(remaining[0]?.key ?? null)
        }
        return remaining
      })
      toast.success(`Deleted "${name}"`)
    } catch (err) {
      toast.error(extractApiErrorMessage(err, 'Could not delete template.'))
    }
  }

  const handleCopyLatex = async () => {
    if (!latexDraft) return
    try {
      await navigator.clipboard.writeText(latexDraft)
      setCopiedLatex(true)
      setTimeout(() => setCopiedLatex(false), 1800)
      toast.success('LaTeX copied to clipboard')
    } catch {
      toast.error('Clipboard copy failed')
    }
  }

  const selectedListItem = templates.find((t) => t.key === activeKey) || null

  return (
    <main className="app-page px-4 sm:px-8 py-8">
      <div className="max-w-[74rem] mx-auto space-y-6">
        {/* Page Header */}
        <div className="flex flex-wrap items-end justify-between gap-4 pb-5 border-b border-[var(--gf-line)]">
          <div>
            <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full bg-[var(--gf-accent-soft)] border border-[var(--gf-accent-border)] text-[var(--gf-accent)] text-xs font-medium mb-2">
              <Wand2 className="w-3.5 h-3.5" />
              Groq LaTeX Template Studio
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-[var(--gf-brand)]">
              Your Templates
            </h1>
            <p className="text-sm text-[var(--gf-text)] mt-1 max-w-2xl">
              Found a resume layout online? Upload or <kbd className="px-1.5 py-0.5 text-[11px] font-mono rounded border border-[var(--gf-line)] bg-[var(--gf-surface)]">Ctrl+V</kbd> paste a screenshot, PDF, or copied text — the Groq agent converts it into a reusable, compilable LaTeX template with live preview.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <Link to="/secrets" className="btn-secondary text-xs py-2 px-3">
              <KeyRound className="w-3.5 h-3.5" />
              Groq Key
            </Link>
            <Link to="/jd-resume" className="btn-primary text-xs py-2 px-3.5">
              <Sparkles className="w-3.5 h-3.5" />
              Use in JD Resume
            </Link>
          </div>
        </div>

        {/* Main 2-column Studio */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT: Add Your Template Form (5 cols) */}
          <section className="lg:col-span-5 card p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-[var(--gf-brand)] flex items-center gap-2">
                <FilePlus2 className="w-4 h-4 text-[var(--gf-accent)]" />
                Add Your Template
              </h2>
              <span className="text-[11px] font-mono text-[var(--gf-muted)]">
                Groq Agent
              </span>
            </div>

            {/* Source Mode Tabs */}
            <div className="grid grid-cols-3 gap-1.5 p-1 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)]">
              {(
                [
                  ['screenshot', 'Screenshot', ImageIcon],
                  ['pdf', 'PDF File', FileText],
                  ['text', 'Copied Text', Code2],
                ] as const
              ).map(([modeKey, label, Icon]) => (
                <button
                  key={modeKey}
                  type="button"
                  onClick={() => setInputMode(modeKey)}
                  className={`flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-md text-xs font-medium transition-colors ${
                    inputMode === modeKey
                      ? 'bg-[var(--gf-accent)] text-white shadow-sm'
                      : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  {label}
                </button>
              ))}
            </div>

            <form onSubmit={handleGenerate} className="space-y-4">
              {inputMode !== 'text' ? (
                <div
                  onDragOver={(e) => {
                    e.preventDefault()
                    setDragging(true)
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setDragging(false)
                    const f = e.dataTransfer.files?.[0]
                    if (f) handlePickedFile(f)
                  }}
                  onClick={() => fileInputRef.current?.click()}
                  className={`relative rounded-xl border-2 border-dashed p-5 text-center cursor-pointer transition-colors ${
                    dragging
                      ? 'border-[var(--gf-accent)] bg-[var(--gf-accent-soft)]'
                      : 'border-[var(--gf-control)] bg-[var(--gf-paper)] hover:border-[var(--gf-accent)]'
                  }`}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept={
                      inputMode === 'screenshot'
                        ? 'image/png,image/jpeg,image/webp'
                        : 'application/pdf,.pdf'
                    }
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0]
                      if (f) handlePickedFile(f)
                    }}
                  />

                  {localImagePreview && inputMode === 'screenshot' ? (
                    <div className="space-y-2">
                      <img
                        src={localImagePreview}
                        alt="Uploaded resume screenshot preview"
                        className="max-h-52 mx-auto rounded-md border border-[var(--gf-line)] shadow-sm object-contain bg-white"
                      />
                      <p className="text-xs font-medium text-[var(--gf-brand)] truncate">
                        {selectedFile?.name}
                      </p>
                      <p className="text-[11px] text-[var(--gf-muted)]">
                        Click or paste another screenshot to replace
                      </p>
                    </div>
                  ) : selectedFile ? (
                    <div className="space-y-1.5 py-3">
                      <FileText className="w-8 h-8 mx-auto text-[var(--gf-accent)]" />
                      <p className="text-xs font-semibold text-[var(--gf-brand)]">
                        {selectedFile.name}
                      </p>
                      <p className="text-[11px] text-[var(--gf-muted)]">
                        {(selectedFile.size / 1024).toFixed(1)} KB · Click to change file
                      </p>
                    </div>
                  ) : (
                    <div className="space-y-2 py-3">
                      <div className="w-10 h-10 rounded-full bg-[var(--gf-accent-soft)] border border-[var(--gf-accent-border)] text-[var(--gf-accent)] flex items-center justify-center mx-auto">
                        {inputMode === 'screenshot' ? (
                          <ClipboardPaste className="w-5 h-5" />
                        ) : (
                          <Upload className="w-5 h-5" />
                        )}
                      </div>
                      <p className="text-xs font-semibold text-[var(--gf-brand)]">
                        {inputMode === 'screenshot'
                          ? 'Drop screenshot, click to browse, or press Ctrl+V'
                          : 'Drop resume PDF here or click to browse'}
                      </p>
                      <p className="text-[11px] text-[var(--gf-muted)]">
                        {inputMode === 'screenshot'
                          ? 'PNG, JPG, or WEBP up to 8 MB'
                          : 'PDF up to 8 MB (visual layout + fonts extracted)'}
                      </p>
                    </div>
                  )}
                </div>
              ) : (
                <div>
                  <label htmlFor="template-pasted-text" className="label">
                    Copied Resume Text, HTML, or LaTeX *
                  </label>
                  <textarea
                    id="template-pasted-text"
                    rows={8}
                    value={pastedText}
                    onChange={(e) => setPastedText(e.target.value)}
                    placeholder="Paste resume text copied from online, layout structure, or existing LaTeX code..."
                    className="textarea font-mono text-xs"
                  />
                </div>
              )}

              <div>
                <label htmlFor="custom-template-name" className="label">
                  Template Name <span className="text-[var(--gf-muted)] font-normal">(optional)</span>
                </label>
                <input
                  id="custom-template-name"
                  type="text"
                  value={templateName}
                  onChange={(e) => setTemplateName(e.target.value)}
                  placeholder="e.g. Stripe Two-Column Navy"
                  className="input text-xs"
                />
              </div>

              <div>
                <label htmlFor="custom-template-notes" className="label">
                  Style / Layout Instructions <span className="text-[var(--gf-muted)] font-normal">(optional)</span>
                </label>
                <input
                  id="custom-template-notes"
                  type="text"
                  value={styleNotes}
                  onChange={(e) => setStyleNotes(e.target.value)}
                  placeholder="e.g. Keep blue section headers, tight 1-page spacing, 2-column skills"
                  className="input text-xs"
                />
              </div>

              <button
                type="submit"
                disabled={generating}
                className="btn-primary w-full justify-center text-xs py-2.5"
              >
                {generating ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Groq Agent Generating LaTeX &amp; Preview…
                  </>
                ) : (
                  <>
                    <Wand2 className="w-4 h-4" />
                    Generate LaTeX Template with Groq
                  </>
                )}
              </button>
            </form>
          </section>

          {/* RIGHT: Saved Custom Templates + Live Preview Inspector (7 cols) */}
          <section className="lg:col-span-7 space-y-5">
            {/* Saved Templates List */}
            <div className="card p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-bold text-[var(--gf-brand)]">
                  Saved Custom Templates ({templates.length})
                </h2>
                <button
                  type="button"
                  onClick={() => void loadCustomTemplates()}
                  className="btn-ghost text-xs py-1 px-2"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingList ? 'animate-spin' : ''}`} />
                  Refresh
                </button>
              </div>

              {loadingList && templates.length === 0 ? (
                <div className="py-10 flex items-center justify-center gap-2 text-xs text-[var(--gf-muted)]">
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Loading your templates…
                </div>
              ) : templates.length === 0 ? (
                <div className="py-10 text-center space-y-2 border border-dashed border-[var(--gf-line)] rounded-lg bg-[var(--gf-paper)] px-4">
                  <ImageIcon className="w-7 h-7 mx-auto text-[var(--gf-muted)] opacity-60" />
                  <p className="text-sm font-medium text-[var(--gf-brand)]">
                    No custom templates yet
                  </p>
                  <p className="text-xs text-[var(--gf-muted)] max-w-md mx-auto">
                    Upload a screenshot or paste copied resume text on the left — Groq will generate the LaTeX and add it to your template selector with live preview.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {templates.map((tpl) => {
                    const isActive = tpl.key === activeKey
                    return (
                      <div
                        key={tpl.key}
                        className={`rounded-lg border p-3 flex gap-3 transition-all bg-[var(--gf-paper)] ${
                          isActive
                            ? 'border-[var(--gf-accent)] ring-2 ring-[var(--gf-accent-border)]'
                            : 'border-[var(--gf-line)] hover:border-[var(--gf-control)]'
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            setActiveKey(tpl.key)
                            setInspectorTab('image')
                          }}
                          className="w-16 h-20 rounded border border-[var(--gf-line)] bg-white overflow-hidden flex-shrink-0"
                          title="Preview this template"
                        >
                          <img
                            src={templatesApi.getPreviewImageUrl(tpl)}
                            alt={`${tpl.label} preview`}
                            className="w-full h-full object-cover object-top"
                          />
                        </button>

                        <div className="min-w-0 flex-1 flex flex-col">
                          <div className="flex items-start justify-between gap-1">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveKey(tpl.key)
                                setInspectorTab('image')
                              }}
                              className="text-left text-xs font-bold text-[var(--gf-brand)] truncate hover:text-[var(--gf-accent)]"
                            >
                              {tpl.name}
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleDelete(tpl.key, tpl.name)}
                              aria-label={`Delete ${tpl.name}`}
                              title="Delete template"
                              className="text-[var(--gf-muted)] hover:text-red-500 p-0.5 flex-shrink-0"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>

                          <div className="flex flex-wrap items-center gap-1 mt-1">
                            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[var(--gf-accent-soft)] text-[var(--gf-accent)] border border-[var(--gf-accent-border)]">
                              {tpl.tag || 'Custom'}
                            </span>
                            {tpl.compiled_ok && (
                              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20">
                                PDF Ready
                              </span>
                            )}
                          </div>

                          <p className="text-[11px] text-[var(--gf-muted)] line-clamp-2 mt-1">
                            {tpl.description}
                          </p>

                          <div className="mt-auto pt-2 flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveKey(tpl.key)
                                setInspectorTab('image')
                              }}
                              className="btn-secondary py-1 px-2 text-[11px]"
                            >
                              <Eye className="w-3 h-3" />
                              Preview
                            </button>
                            <button
                              type="button"
                              onClick={() => navigate(`/jd-resume?template=${encodeURIComponent(tpl.key)}`)}
                              className="btn-primary py-1 px-2 text-[11px]"
                            >
                              Use
                            </button>
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>

            {/* Live Preview & LaTeX Inspector */}
            {selectedListItem && (
              <div className="card overflow-hidden">
                <div className="px-4 py-3 border-b border-[var(--gf-line)] bg-[var(--gf-surface)] flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="text-sm font-bold text-[var(--gf-brand)] truncate">
                      {selectedListItem.name}
                    </h3>
                    <p className="text-[11px] text-[var(--gf-muted)] truncate">
                      {selectedListItem.model_used
                        ? `Generated with ${selectedListItem.model_used}`
                        : 'Custom LaTeX template'}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        navigate(`/jd-resume?template=${encodeURIComponent(selectedListItem.key)}`)
                      }
                      className="btn-primary py-1.5 px-3 text-xs"
                    >
                      <Sparkles className="w-3.5 h-3.5" />
                      Use in JD Resume
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        navigate(`/editor/new?template=${encodeURIComponent(selectedListItem.key)}`)
                      }
                      className="btn-secondary py-1.5 px-3 text-xs"
                    >
                      <ExternalLink className="w-3.5 h-3.5" />
                      Editor
                    </button>
                  </div>
                </div>

                {/* Preview Tabs */}
                <div className="px-4 py-2.5 border-b border-[var(--gf-line)] bg-[var(--gf-surface-soft)] flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)] p-0.5 gap-1">
                    {(
                      [
                        ['image', 'Visual Preview', ImageIcon],
                        ['pdf', 'PDF Preview', FileText],
                        ['latex', 'LaTeX Source', Code2],
                      ] as const
                    ).map(([tabKey, label, Icon]) => (
                      <button
                        key={tabKey}
                        type="button"
                        onClick={() => setInspectorTab(tabKey)}
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                          inspectorTab === tabKey
                            ? 'bg-[var(--gf-accent)] text-white'
                            : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5" />
                        {label}
                      </button>
                    ))}
                  </div>

                  {inspectorTab === 'image' && (
                    <button
                      type="button"
                      onClick={() => setZoomed((z) => !z)}
                      className="btn-ghost py-1 px-2 text-xs"
                    >
                      {zoomed ? <ZoomOut className="w-3.5 h-3.5" /> : <ZoomIn className="w-3.5 h-3.5" />}
                      {zoomed ? 'Fit' : 'Zoom'}
                    </button>
                  )}

                  {inspectorTab === 'latex' && (
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void handleCopyLatex()}
                        className="btn-secondary py-1 px-2.5 text-xs"
                      >
                        {copiedLatex ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                        {copiedLatex ? 'Copied' : 'Copy'}
                      </button>
                      <button
                        type="button"
                        disabled={savingLatex}
                        onClick={() => void handleSaveAndRecompile()}
                        className="btn-primary py-1 px-2.5 text-xs"
                      >
                        {savingLatex ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Save className="w-3.5 h-3.5" />
                        )}
                        Save &amp; Recompile
                      </button>
                    </div>
                  )}
                </div>

                {/* Inspector Body */}
                <div className="p-4 bg-[var(--gf-paper)] min-h-[380px]">
                  {inspectorTab === 'image' && (
                    <div className="flex justify-center">
                      <div
                        className={`rounded-lg border border-[var(--gf-line)] bg-white shadow-md overflow-hidden transition-all ${
                          zoomed ? 'w-full' : 'w-full max-w-[420px]'
                        }`}
                      >
                        <img
                          src={templatesApi.getPreviewImageUrl(selectedListItem)}
                          alt={`${selectedListItem.name} visual preview`}
                          className="w-full h-auto object-contain bg-white"
                        />
                      </div>
                    </div>
                  )}

                  {inspectorTab === 'pdf' && (
                    <div className="space-y-3">
                      {pdfLoading ? (
                        <div className="h-[420px] flex items-center justify-center gap-2 text-xs text-[var(--gf-muted)]">
                          <Loader2 className="w-4 h-4 animate-spin" />
                          Loading compiled PDF preview…
                        </div>
                      ) : pdfError ? (
                        <div className="h-[260px] flex flex-col items-center justify-center text-center gap-3 px-4">
                          <p className="text-xs text-red-500">{pdfError}</p>
                          <button
                            type="button"
                            onClick={() => setInspectorTab('latex')}
                            className="btn-secondary text-xs py-1.5 px-3"
                          >
                            Edit LaTeX Source
                          </button>
                        </div>
                      ) : pdfBlobUrl ? (
                        <>
                          <iframe
                            src={pdfBlobUrl}
                            title={`${selectedListItem.name} PDF preview`}
                            className="w-full h-[460px] rounded-lg border border-[var(--gf-line)] bg-white"
                          />
                          <div className="flex justify-end">
                            <a
                              href={pdfBlobUrl}
                              download={`${selectedListItem.key}.pdf`}
                              className="btn-secondary text-xs py-1.5 px-3"
                            >
                              <Download className="w-3.5 h-3.5" />
                              Download Sample PDF
                            </a>
                          </div>
                        </>
                      ) : null}
                    </div>
                  )}

                  {inspectorTab === 'latex' && (
                    <div className="space-y-2">
                      {loadingDetail ? (
                        <div className="h-[340px] flex items-center justify-center gap-2 text-xs text-[var(--gf-muted)]">
                          <Loader2 className="w-4 h-4 animate-spin" />
                          Loading LaTeX source…
                        </div>
                      ) : (
                        <textarea
                          aria-label="Custom template LaTeX source"
                          value={latexDraft}
                          onChange={(e) => setLatexDraft(e.target.value)}
                          rows={18}
                          className="textarea font-mono text-xs leading-relaxed"
                        />
                      )}
                      {activeDetail?.compile_error && (
                        <p className="text-[11px] text-amber-600 dark:text-amber-400 font-mono">
                          Compiler note: {activeDetail.compile_error}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </main>
  )
}
