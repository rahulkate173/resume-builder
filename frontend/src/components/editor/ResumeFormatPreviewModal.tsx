import { useEffect, useMemo, useState } from 'react'
import { useInRouterContext, useNavigate } from 'react-router-dom'
import {
  Check,
  Code2,
  ExternalLink,
  Eye,
  FilePlus2,
  FileText,
  Image as ImageIcon,
  LayoutGrid,
  Loader2,
  Search,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { templatesApi, type TemplateCatalogItem } from '@/api/client'
import {
  ALL_RESUME_TEMPLATES,
  getTemplateByKey,
  registerCustomTemplates,
} from '@/data/templates'

export type CategoryFilter =
  | 'all'
  | 'custom'
  | 'built_in'
  | 'top_pick'
  | 'two_column'
  | 'academic'
  | 'minimal'

interface ResumeFormatPreviewModalProps {
  open: boolean
  selectedKey: string
  initialMode?: 'gallery' | 'preview'
  initialCategory?: CategoryFilter
  onSelect: (key: string) => void
  onClose: () => void
}

type PreviewTab = 'image' | 'pdf' | 'latex'

const PAGE_SIZE = 24

function BuiltInTemplateMockup({
  templateKey,
  compact = false,
}: {
  templateKey: string
  compact?: boolean
}) {
  const isClassic = templateKey === 'classic'
  const isModern = templateKey === 'modern'
  const isCompact = templateKey === 'compact'

  return (
    <div
      className={`w-full h-full bg-white text-zinc-900 select-none overflow-hidden flex flex-col ${
        compact ? 'p-2.5 text-[5px] leading-[1.35]' : 'p-7 text-[10px] leading-[1.45]'
      }`}
      style={{
        fontFamily: isClassic
          ? 'Georgia, "Times New Roman", serif'
          : isModern
            ? '"Inter", system-ui, sans-serif'
            : 'Arial, Helvetica, sans-serif',
      }}
    >
      {/* Header */}
      <div
        className={`${
          isModern ? 'flex items-end justify-between border-b-2 border-zinc-900 pb-1.5' : 'text-center border-b border-zinc-800 pb-1.5'
        } mb-2`}
      >
        <div>
          <div
            className={`font-bold tracking-tight ${
              compact ? 'text-[8px]' : 'text-[17px]'
            } ${isClassic ? 'uppercase tracking-wider' : ''}`}
          >
            Alex Morgan
          </div>
          {!compact && (
            <div className="text-[9px] text-zinc-600 mt-0.5">
              Senior Software Engineer · San Francisco, CA
            </div>
          )}
        </div>
        <div className={`${isModern ? 'font-mono text-right' : ''} text-zinc-600 ${compact ? 'text-[4.5px]' : 'text-[8.5px]'}`}>
          alex@example.com · github.com/alexm · linkedin.com/in/alexm
        </div>
      </div>

      {/* Body */}
      <div className={`flex-1 ${isCompact ? 'grid grid-cols-2 gap-3' : 'space-y-2'}`}>
        <div className="space-y-2">
          <div>
            <div className={`font-bold uppercase tracking-wider border-b border-zinc-400 mb-1 ${compact ? 'text-[5px]' : 'text-[9.5px]'}`}>
              Experience
            </div>
            <div className="flex justify-between font-semibold">
              <span>Stripe</span>
              <span className="font-normal text-zinc-600">2022 – Present</span>
            </div>
            <div className="italic text-zinc-600 mb-0.5">Staff Backend Engineer</div>
            <ul className="list-disc pl-3 space-y-0.5 text-zinc-800">
              <li>Reduced p99 payment API latency by 42% across distributed Go &amp; Python services.</li>
              <li>Architected idempotent ledger pipeline handling 18k requests/min with 99.99% SLA.</li>
            </ul>
          </div>

          <div>
            <div className="flex justify-between font-semibold">
              <span>Vercel</span>
              <span className="font-normal text-zinc-600">2020 – 2022</span>
            </div>
            <div className="italic text-zinc-600 mb-0.5">Software Engineer</div>
            <ul className="list-disc pl-3 space-y-0.5 text-zinc-800">
              <li>Built edge build cache invalidation cutting median deploy duration by 35%.</li>
            </ul>
          </div>

          {!isCompact && (
            <div>
              <div className={`font-bold uppercase tracking-wider border-b border-zinc-400 mb-1 ${compact ? 'text-[5px]' : 'text-[9.5px]'}`}>
                Projects
              </div>
              <div className="font-semibold">
                Distributed Job Queue <span className="font-normal italic text-zinc-600">| Rust, Redis, gRPC</span>
              </div>
              <ul className="list-disc pl-3 space-y-0.5 text-zinc-800">
                <li>Implemented deterministic work-stealing scheduler with sub-5ms dispatch overhead.</li>
              </ul>
            </div>
          )}
        </div>

        <div className="space-y-2">
          <div>
            <div className={`font-bold uppercase tracking-wider border-b border-zinc-400 mb-1 ${compact ? 'text-[5px]' : 'text-[9.5px]'}`}>
              Education
            </div>
            <div className="flex justify-between font-semibold">
              <span>University of California, Berkeley</span>
              <span className="font-normal text-zinc-600">2016 – 2020</span>
            </div>
            <div className="italic text-zinc-600">B.S. in Electrical Engineering &amp; Computer Science · GPA: 3.9/4.0</div>
          </div>

          <div>
            <div className={`font-bold uppercase tracking-wider border-b border-zinc-400 mb-1 ${compact ? 'text-[5px]' : 'text-[9.5px]'}`}>
              Technical Skills
            </div>
            <div className="text-zinc-800">
              <span className="font-semibold">Languages:</span> Python, TypeScript, Go, Rust, SQL
            </div>
            <div className="text-zinc-800">
              <span className="font-semibold">Systems:</span> FastAPI, React, PostgreSQL, Redis, Docker, Kubernetes
            </div>
          </div>

          {isCompact && (
            <div>
              <div className={`font-bold uppercase tracking-wider border-b border-zinc-400 mb-1 ${compact ? 'text-[5px]' : 'text-[9.5px]'}`}>
                Projects
              </div>
              <div className="font-semibold">Distributed Job Queue · Rust, gRPC</div>
              <ul className="list-disc pl-3 space-y-0.5 text-zinc-800">
                <li>Sub-5ms task dispatch with adaptive backpressure.</li>
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function TemplateThumbnail({
  template,
  compact = true,
  onOpenPdfPreview,
}: {
  template: TemplateCatalogItem
  compact?: boolean
  onOpenPdfPreview?: () => void
}) {
  const [imgLoaded, setImgLoaded] = useState(false)
  const [imgError, setImgError] = useState(false)
  const [fallbackTried, setFallbackTried] = useState(false)

  const primarySrc = templatesApi.getPreviewImageUrl(template)
  const apiSrc = templatesApi.getFallbackThumbnailUrl(template.key)

  useEffect(() => {
    setImgLoaded(false)
    setImgError(false)
    setFallbackTried(false)
  }, [template.key, primarySrc])

  if (template.source === 'built_in') {
    return <BuiltInTemplateMockup templateKey={template.key} compact={compact} />
  }

  if (imgError) {
    return (
      <div
        className={`w-full h-full flex flex-col items-center justify-center gap-2 bg-[var(--gf-surface-soft)] text-[var(--gf-muted)] text-center ${
          compact ? 'p-3' : 'min-h-[360px] p-6'
        }`}
      >
        <FileText className={`${compact ? 'w-6 h-6' : 'w-9 h-9'} opacity-40`} />
        <span className={`${compact ? 'text-[11px]' : 'text-sm'} font-medium line-clamp-2 text-[var(--gf-text)]`}>
          {template.label}
        </span>
        <span className="text-[10px] font-mono opacity-75">
          {template.documentclass ? `\\documentclass{${template.documentclass}}` : 'LaTeX CV'}
        </span>
        {!compact && onOpenPdfPreview && (
          <button
            type="button"
            onClick={onOpenPdfPreview}
            className="btn-secondary text-xs py-1.5 px-3 mt-1"
          >
            <FileText className="w-3.5 h-3.5" />
            Preview unavailable — View PDF Preview
          </button>
        )}
      </div>
    )
  }

  return (
    <div className="relative w-full h-full bg-white">
      {!imgLoaded && (
        <div
          aria-hidden="true"
          className={`w-full h-full animate-pulse bg-zinc-100 flex flex-col justify-between ${
            compact ? 'p-3' : 'min-h-[380px] p-6'
          }`}
        >
          <div className="space-y-2">
            <div className="h-3.5 w-2/3 rounded bg-zinc-200" />
            <div className="h-2 w-1/2 rounded bg-zinc-200" />
          </div>
          <div className="space-y-2">
            <div className="h-2.5 w-full rounded bg-zinc-200" />
            <div className="h-2.5 w-5/6 rounded bg-zinc-200" />
            <div className="h-2.5 w-4/6 rounded bg-zinc-200" />
          </div>
          <div className="space-y-2">
            <div className="h-2.5 w-full rounded bg-zinc-200" />
            <div className="h-2.5 w-3/4 rounded bg-zinc-200" />
          </div>
        </div>
      )}
      <img
        src={fallbackTried ? apiSrc : primarySrc}
        alt={`${template.label} preview`}
        loading="lazy"
        onLoad={() => setImgLoaded(true)}
        onError={() => {
          if (!fallbackTried && primarySrc !== apiSrc) {
            setFallbackTried(true)
          } else {
            setImgError(true)
          }
        }}
        className={`${
          imgLoaded ? 'relative opacity-100' : 'absolute inset-0 opacity-0'
        } w-full h-full object-cover object-top bg-white transition-opacity duration-200`}
      />
    </div>
  )
}

function matchesCategory(tpl: TemplateCatalogItem, category: CategoryFilter): boolean {
  if (category === 'all') return true
  if (category === 'custom') return tpl.source === 'custom'
  if (category === 'built_in') return tpl.source === 'built_in'
  if (category === 'top_pick') return Boolean(tpl.top_pick)
  const hay = `${tpl.label} ${tpl.description} ${tpl.documentclass || ''} ${(tpl.tags || []).join(' ')}`.toLowerCase()
  if (category === 'two_column') {
    return /two[- ]column|sidebar|altacv|twenty|hipster|paracol|multicol|compact/.test(hay)
  }
  if (category === 'academic') {
    return /academic|curriculum|vitae|phd|research|harvard|professor|scholar|classic|publication/.test(hay)
  }
  if (category === 'minimal') {
    return /minimal|modern|clean|simple|ats|executive|jake|developer/.test(hay)
  }
  return true
}

export default function ResumeFormatPreviewModal({
  open,
  selectedKey,
  initialMode = 'gallery',
  initialCategory = 'all',
  onSelect,
  onClose,
}: ResumeFormatPreviewModalProps) {
  const [catalog, setCatalog] = useState<TemplateCatalogItem[]>(ALL_RESUME_TEMPLATES)
  const [mode, setMode] = useState<'gallery' | 'preview'>(initialMode)
  const [previewKey, setPreviewKey] = useState<string>(selectedKey || 'executive')
  const [previewTab, setPreviewTab] = useState<PreviewTab>('image')
  const [search, setSearch] = useState('')
  const [pageFilter, setPageFilter] = useState<number | 'all'>('all')
  const [category, setCategory] = useState<CategoryFilter>(initialCategory)
  const [gridPage, setGridPage] = useState(1)
  const [zoomed, setZoomed] = useState(false)
  const [latexCache, setLatexCache] = useState<Record<string, string>>({})
  const [latexLoading, setLatexLoading] = useState(false)
  const [customPdfUrl, setCustomPdfUrl] = useState<string | null>(null)
  const [customPdfLoading, setCustomPdfLoading] = useState(false)
  const [customPdfError, setCustomPdfError] = useState<string | null>(null)
  const inRouter = useInRouterContext()
  const navigate = inRouter ? useNavigate() : null

  // Refresh catalog from backend if available (picks up custom + server-side updates)
  useEffect(() => {
    if (!open) return
    setMode(initialMode)
    setCategory(initialCategory)
    setPreviewKey(selectedKey || 'executive')
    setPreviewTab('image')
    setZoomed(false)
    let cancelled = false
    templatesApi
      .list()
      .then((res) => {
        if (cancelled) return
        const customItems = res.data.custom || []
        registerCustomTemplates(customItems)
        const combined = [
          ...customItems,
          ...(res.data.built_in || []),
          ...(res.data.overleaf || []),
        ]
        if (combined.length > 0) {
          setCatalog(combined)
          if (initialCategory === 'custom' && customItems.length > 0 && !customItems.some((c) => c.key === selectedKey)) {
            setPreviewKey(customItems[0].key)
          }
        }
      })
      .catch(() => {
        // Keep bundled catalog when API is unreachable / in unit tests
      })
    return () => {
      cancelled = true
    }
  }, [open, initialMode, initialCategory, selectedKey])

  // Escape key closes modal
  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  const previewTemplate = useMemo(
    () =>
      catalog.find((t) => t.key.toLowerCase() === previewKey.toLowerCase()) ||
      getTemplateByKey(previewKey) ||
      catalog[0],
    [catalog, previewKey]
  )

  const customCount = useMemo(
    () => catalog.filter((t) => t.source === 'custom').length,
    [catalog]
  )

  // Load authenticated PDF blob when switching to PDF tab for a custom template
  useEffect(() => {
    if (!open || previewTab !== 'pdf' || previewTemplate?.source !== 'custom') {
      return
    }
    let cancelled = false
    let createdUrl: string | null = null
    setCustomPdfLoading(true)
    setCustomPdfError(null)
    templatesApi
      .fetchCustomPdfBlobUrl(previewTemplate.key)
      .then((url) => {
        if (cancelled) {
          URL.revokeObjectURL(url)
          return
        }
        createdUrl = url
        setCustomPdfUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev)
          return url
        })
      })
      .catch(() => {
        if (!cancelled) {
          setCustomPdfError('Could not load compiled PDF preview for this custom template.')
        }
      })
      .finally(() => {
        if (!cancelled) setCustomPdfLoading(false)
      })
    return () => {
      cancelled = true
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [open, previewTab, previewTemplate?.key, previewTemplate?.source])

  // Fetch LaTeX source when switching to LaTeX tab
  useEffect(() => {
    if (!open || previewTab !== 'latex' || !previewTemplate) return
    if (latexCache[previewTemplate.key]) return
    let cancelled = false
    setLatexLoading(true)
    templatesApi
      .get(previewTemplate.key)
      .then((res) => {
        if (cancelled) return
        setLatexCache((prev) => ({
          ...prev,
          [previewTemplate.key]: res.data.latex_source || '% Source unavailable',
        }))
      })
      .catch(() => {
        if (cancelled) return
        setLatexCache((prev) => ({
          ...prev,
          [previewTemplate.key]: '% Connect backend API to inspect full LaTeX source.',
        }))
      })
      .finally(() => {
        if (!cancelled) setLatexLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, previewTab, previewTemplate, latexCache])

  const availablePages = useMemo(() => {
    const pages = new Set<number>()
    for (const item of catalog) {
      if (item.source === 'overleaf' && item.page > 0) pages.add(item.page)
    }
    return Array.from(pages).sort((a, b) => a - b)
  }, [catalog])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return catalog.filter((item) => {
      if (pageFilter !== 'all' && item.page !== pageFilter) return false
      if (!matchesCategory(item, category)) return false
      if (!q) return true
      return (
        item.label.toLowerCase().includes(q) ||
        item.name.toLowerCase().includes(q) ||
        (item.author || '').toLowerCase().includes(q) ||
        (item.description || '').toLowerCase().includes(q) ||
        (item.documentclass || '').toLowerCase().includes(q) ||
        (item.tags || []).some((t) => t.toLowerCase().includes(q))
      )
    })
  }, [catalog, pageFilter, category, search])

  useEffect(() => {
    setGridPage(1)
  }, [search, pageFilter, category])

  const totalGridPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const visibleItems = filtered.slice((gridPage - 1) * PAGE_SIZE, gridPage * PAGE_SIZE)

  if (!open || !previewTemplate) return null

  const handleConfirmSelection = () => {
    onSelect(previewTemplate.key)
    onClose()
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Resume Format Gallery and Preview"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-3 sm:p-5"
      onClick={onClose}
    >
      <div
        className="w-full max-w-6xl h-[90vh] flex flex-col rounded-xl border border-[var(--gf-line)] bg-[var(--gf-paper)] text-[var(--gf-ink)] shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 border-b border-[var(--gf-line)] bg-[var(--gf-surface)]">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-[var(--gf-accent-soft)] border border-[var(--gf-accent-border)] flex items-center justify-center text-[var(--gf-accent)] flex-shrink-0">
              <LayoutGrid className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm sm:text-base font-bold text-[var(--gf-brand)] truncate">
                Resume Format Gallery &amp; Live Preview
              </h2>
              <p className="text-[11px] text-[var(--gf-muted)] truncate">
                {catalog.length} formats · Built-in ATS + Overleaf CV gallery (pages 1–36)
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)] p-0.5">
              <button
                type="button"
                onClick={() => setMode('gallery')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                  mode === 'gallery'
                    ? 'bg-[var(--gf-accent)] text-white'
                    : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                }`}
              >
                Browse All ({catalog.length})
              </button>
              <button
                type="button"
                onClick={() => setMode('preview')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                  mode === 'preview'
                    ? 'bg-[var(--gf-accent)] text-white'
                    : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                }`}
              >
                Focused Preview
              </button>
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close template preview"
              className="btn-ghost w-8 h-8 p-0 justify-center"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Main Content */}
        <div className="flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden">
          {/* LEFT: Gallery List & Filters */}
          {mode === 'gallery' && (
            <div className="lg:w-[54%] flex flex-col min-h-0 border-b lg:border-b-0 lg:border-r border-[var(--gf-line)] bg-[var(--gf-surface-soft)]">
              {/* Filter bar */}
              <div className="p-3.5 border-b border-[var(--gf-line)] bg-[var(--gf-surface)] space-y-2.5">
                <div className="flex flex-wrap gap-2">
                  <div className="relative flex-1 min-w-[180px]">
                    <Search className="w-3.5 h-3.5 text-[var(--gf-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="search"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Search CV formats, styles, authors…"
                      aria-label="Search resume formats"
                      className="input pl-8 py-1.5 text-xs"
                    />
                  </div>
                  <select
                    aria-label="Filter by Overleaf page"
                    value={pageFilter}
                    onChange={(e) =>
                      setPageFilter(e.target.value === 'all' ? 'all' : Number(e.target.value))
                    }
                    className="input w-auto py-1.5 text-xs font-mono"
                  >
                    <option value="all">All Pages</option>
                    {availablePages.map((p) => (
                      <option key={p} value={p}>
                        Overleaf Page {p}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      ['all', 'All'],
                      ['custom', `Your Templates (${customCount})`],
                      ['built_in', 'Built-in ATS'],
                      ['top_pick', 'Top Picks'],
                      ['minimal', 'Minimal / ATS'],
                      ['two_column', 'Two-Column'],
                      ['academic', 'Academic'],
                    ] as Array<[CategoryFilter, string]>
                  ).map(([catKey, catLabel]) => (
                    <button
                      key={catKey}
                      type="button"
                      onClick={() => setCategory(catKey)}
                      className={`px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors ${
                        category === catKey
                          ? 'bg-[var(--gf-accent-soft)] border-[var(--gf-accent-border)] text-[var(--gf-accent)]'
                          : 'bg-[var(--gf-paper)] border-[var(--gf-line)] text-[var(--gf-text)] hover:border-[var(--gf-control)]'
                      }`}
                    >
                      {catLabel}
                    </button>
                  ))}
                  <span className="ml-auto text-[11px] font-mono text-[var(--gf-muted)]">
                    {filtered.length} shown
                  </span>
                </div>
              </div>

              {/* Grid */}
              <div className="flex-1 overflow-y-auto p-3.5">
                {visibleItems.length === 0 ? (
                  <div className="h-48 flex flex-col items-center justify-center text-center text-[var(--gf-muted)] gap-2 px-4">
                    <Search className="w-6 h-6 opacity-40" />
                    <p className="text-xs">
                      {category === 'custom'
                        ? 'You have not added any custom templates yet.'
                        : 'No resume formats match your filter.'}
                    </p>
                    {category === 'custom' ? (
                      <button
                        type="button"
                        onClick={() => {
                          onClose()
                          if (navigate) navigate('/templates')
                          else window.location.assign('/templates')
                        }}
                        className="btn-primary text-xs py-1.5 px-3"
                      >
                        <FilePlus2 className="w-3.5 h-3.5" />
                        Add Your Template with Groq
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setSearch('')
                          setPageFilter('all')
                          setCategory('all')
                        }}
                        className="btn-secondary text-xs py-1 px-2.5"
                      >
                        Reset filters
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                    {visibleItems.map((tpl) => {
                      const isPreviewing = tpl.key === previewTemplate.key
                      const isSelected = tpl.key === selectedKey
                      return (
                        <div
                          key={tpl.key}
                          className={`group rounded-lg border bg-[var(--gf-paper)] overflow-hidden flex flex-col transition-all ${
                            isPreviewing
                              ? 'border-[var(--gf-accent)] ring-2 ring-[var(--gf-accent-border)]'
                              : 'border-[var(--gf-line)] hover:border-[var(--gf-control)]'
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setPreviewKey(tpl.key)
                              setPreviewTab('image')
                            }}
                            className="relative aspect-[3/4] w-full overflow-hidden bg-white border-b border-[var(--gf-line)] text-left"
                          >
                            <TemplateThumbnail template={tpl} compact />
                            <div className="absolute top-1.5 left-1.5 flex flex-wrap gap-1">
                              <span className="px-1.5 py-0.5 rounded text-[9px] font-mono font-semibold bg-black/75 text-white">
                                {tpl.source === 'built_in'
                                  ? tpl.tag
                                  : tpl.source === 'custom'
                                    ? 'Yours'
                                    : `p.${tpl.page}`}
                              </span>
                              {tpl.top_pick && (
                                <span className="px-1.5 py-0.5 rounded text-[9px] font-mono font-semibold bg-amber-500 text-black">
                                  Top
                                </span>
                              )}
                            </div>
                            {isSelected && (
                              <span className="absolute top-1.5 right-1.5 w-5 h-5 rounded-full bg-emerald-500 text-white flex items-center justify-center shadow">
                                <Check className="w-3 h-3" />
                              </span>
                            )}
                          </button>

                          <div className="p-2 flex flex-col gap-1.5 flex-1">
                            <div className="text-xs font-semibold text-[var(--gf-brand)] line-clamp-1" title={tpl.label}>
                              {tpl.label}
                            </div>
                            <div className="text-[10px] text-[var(--gf-muted)] line-clamp-1">
                              {tpl.author || (tpl.source === 'built_in' ? tpl.tag : 'Overleaf CV')}
                            </div>
                            <div className="mt-auto pt-1 flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => {
                                  setPreviewKey(tpl.key)
                                  setPreviewTab('image')
                                }}
                                className="btn-secondary flex-1 justify-center py-1 px-2 text-[11px]"
                              >
                                <Eye className="w-3 h-3" />
                                Preview
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  onSelect(tpl.key)
                                  onClose()
                                }}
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

              {/* Grid pagination */}
              {totalGridPages > 1 && (
                <div className="px-3.5 py-2.5 border-t border-[var(--gf-line)] bg-[var(--gf-surface)] flex items-center justify-between text-xs">
                  <button
                    type="button"
                    disabled={gridPage <= 1}
                    onClick={() => setGridPage((p) => Math.max(1, p - 1))}
                    className="btn-secondary py-1 px-2.5 text-xs"
                  >
                    Prev
                  </button>
                  <span className="font-mono text-[11px] text-[var(--gf-muted)]">
                    Page {gridPage} / {totalGridPages}
                  </span>
                  <button
                    type="button"
                    disabled={gridPage >= totalGridPages}
                    onClick={() => setGridPage((p) => Math.min(totalGridPages, p + 1))}
                    className="btn-secondary py-1 px-2.5 text-xs"
                  >
                    Next
                  </button>
                </div>
              )}
            </div>
          )}

          {/* RIGHT: Live Preview Inspector */}
          <div className="flex-1 flex flex-col min-h-0 bg-[var(--gf-paper)]">
            {/* Inspector metadata + tabs */}
            <div className="px-5 py-3 border-b border-[var(--gf-line)] bg-[var(--gf-surface)] space-y-2.5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <h3 className="text-sm sm:text-base font-bold text-[var(--gf-brand)]">
                      {previewTemplate.name || previewTemplate.label}
                    </h3>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded-full border border-[var(--gf-accent-border)] bg-[var(--gf-accent-soft)] text-[var(--gf-accent)]">
                      {previewTemplate.source === 'built_in'
                        ? `Built-in · ${previewTemplate.tag}`
                        : previewTemplate.source === 'custom'
                          ? `Your Template · ${previewTemplate.tag || 'Custom'}`
                          : `Overleaf · Page ${previewTemplate.page}`}
                    </span>
                    {previewTemplate.documentclass && (
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded-full border border-[var(--gf-line)] bg-[var(--gf-paper)] text-[var(--gf-muted)]">
                        {previewTemplate.documentclass}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-[var(--gf-text)] mt-1 line-clamp-2">
                    {previewTemplate.description || 'LaTeX CV / Resume format ready for AI tailoring.'}
                  </p>
                  {(previewTemplate.author || previewTemplate.license) && (
                    <p className="text-[11px] text-[var(--gf-muted)] mt-0.5">
                      {previewTemplate.author ? `Author: ${previewTemplate.author}` : ''}
                      {previewTemplate.author && previewTemplate.license ? ' · ' : ''}
                      {previewTemplate.license ? `License: ${previewTemplate.license}` : ''}
                    </p>
                  )}
                </div>

                {(previewTemplate.overleaf_url || (previewTemplate.source === 'overleaf' ? previewTemplate.source_url : undefined)) && (
                  <a
                    href={previewTemplate.overleaf_url || previewTemplate.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="btn-ghost text-xs py-1 px-2 whitespace-nowrap"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    Overleaf
                  </a>
                )}
              </div>

              {/* Preview Mode Tabs */}
              <div className="flex items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)] p-0.5">
                  <button
                    type="button"
                    onClick={() => setPreviewTab('image')}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                      previewTab === 'image'
                        ? 'bg-[var(--gf-accent)] text-white'
                        : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                    }`}
                  >
                    <ImageIcon className="w-3.5 h-3.5" />
                    Visual Preview
                  </button>
                  {(previewTemplate.source === 'overleaf' || previewTemplate.source === 'custom') && (
                    <button
                      type="button"
                      onClick={() => setPreviewTab('pdf')}
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                        previewTab === 'pdf'
                          ? 'bg-[var(--gf-accent)] text-white'
                          : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                      }`}
                    >
                      <FileText className="w-3.5 h-3.5" />
                      PDF Preview
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setPreviewTab('latex')}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                      previewTab === 'latex'
                        ? 'bg-[var(--gf-accent)] text-white'
                        : 'text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
                    }`}
                  >
                    <Code2 className="w-3.5 h-3.5" />
                    LaTeX Source
                  </button>
                </div>

                {previewTab === 'image' && (
                  <button
                    type="button"
                    onClick={() => setZoomed((z) => !z)}
                    className="btn-ghost text-xs py-1 px-2"
                  >
                    {zoomed ? <ZoomOut className="w-3.5 h-3.5" /> : <ZoomIn className="w-3.5 h-3.5" />}
                    {zoomed ? 'Fit Page' : 'Zoom In'}
                  </button>
                )}
              </div>
            </div>

            {/* Inspector Preview Stage */}
            <div className="flex-1 min-h-0 overflow-auto bg-[var(--gf-surface-soft)] p-4 flex items-start justify-center">
              {previewTab === 'image' && (
                <div
                  className={`rounded-lg border border-[var(--gf-line)] bg-white shadow-lg overflow-hidden transition-all ${
                    zoomed ? 'w-full max-w-[820px]' : 'w-full max-w-[440px]'
                  }`}
                >
                  {previewTemplate.source === 'built_in' ? (
                    <div className="aspect-[8.5/11]">
                      <BuiltInTemplateMockup templateKey={previewTemplate.key} compact={false} />
                    </div>
                  ) : (
                    <TemplateThumbnail
                      template={previewTemplate}
                      compact={false}
                      onOpenPdfPreview={() => setPreviewTab('pdf')}
                    />
                  )}
                </div>
              )}

              {previewTab === 'pdf' && previewTemplate.source === 'overleaf' && (
                <div className="w-full h-full flex flex-col gap-2">
                  <iframe
                    src={templatesApi.getPreviewPdfUrl(previewTemplate.key)}
                    title={`${previewTemplate.label} PDF preview`}
                    className="w-full flex-1 min-h-[420px] rounded-lg border border-[var(--gf-line)] bg-white"
                  />
                  {previewTemplate.pdf_url && (
                    <div className="text-right">
                      <a
                        href={previewTemplate.pdf_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-xs text-[var(--gf-accent)] hover:underline inline-flex items-center gap-1"
                      >
                        Open original PDF on Overleaf <ExternalLink className="w-3 h-3" />
                      </a>
                    </div>
                  )}
                </div>
              )}

              {previewTab === 'pdf' && previewTemplate.source === 'custom' && (
                <div className="w-full h-full flex flex-col gap-2">
                  {customPdfLoading ? (
                    <div className="h-64 flex items-center justify-center gap-2 text-xs text-[var(--gf-muted)]">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Loading compiled PDF preview…
                    </div>
                  ) : customPdfError ? (
                    <div className="h-64 flex flex-col items-center justify-center gap-2 text-center text-xs text-red-500">
                      <p>{customPdfError}</p>
                      <button
                        type="button"
                        onClick={() => setPreviewTab('latex')}
                        className="btn-secondary text-xs py-1 px-2.5"
                      >
                        Inspect LaTeX Source
                      </button>
                    </div>
                  ) : customPdfUrl ? (
                    <iframe
                      src={customPdfUrl}
                      title={`${previewTemplate.label} PDF preview`}
                      className="w-full flex-1 min-h-[420px] rounded-lg border border-[var(--gf-line)] bg-white"
                    />
                  ) : null}
                </div>
              )}

              {previewTab === 'latex' && (
                <div className="w-full h-full">
                  {latexLoading ? (
                    <div className="h-48 flex items-center justify-center gap-2 text-xs text-[var(--gf-muted)]">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Loading LaTeX source…
                    </div>
                  ) : (
                    <pre className="w-full min-h-full rounded-lg border border-[var(--gf-line)] bg-zinc-950 text-emerald-300 p-4 text-[11px] font-mono whitespace-pre-wrap overflow-x-auto leading-relaxed">
                      {latexCache[previewTemplate.key] || '% No LaTeX source available.'}
                    </pre>
                  )}
                </div>
              )}
            </div>

            {/* Footer CTA */}
            <div className="px-5 py-3 border-t border-[var(--gf-line)] bg-[var(--gf-surface)] flex items-center justify-between gap-3">
              <div className="text-xs text-[var(--gf-muted)] truncate">
                Selected:{' '}
                <span className="font-semibold text-[var(--gf-brand)]">
                  {previewTemplate.label}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button type="button" onClick={onClose} className="btn-secondary text-xs py-2 px-3">
                  Cancel
                </button>
                <button
                  type="button"
                  id="confirm-resume-format-btn"
                  onClick={handleConfirmSelection}
                  className="btn-primary text-xs py-2 px-4"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  Use This Format
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
