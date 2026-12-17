import { useEffect, useMemo, useState } from 'react'
import { Eye, FilePlus2, FolderHeart, LayoutGrid } from 'lucide-react'
import { templatesApi, type TemplateCatalogItem } from '@/api/client'
import ResumeFormatPreviewModal, {
  type CategoryFilter,
} from '@/components/editor/ResumeFormatPreviewModal'
import {
  ALL_RESUME_TEMPLATES,
  BUILT_IN_TEMPLATES,
  OVERLEAF_TEMPLATES,
  getRegisteredCustomTemplates,
  getTemplateByKey,
  registerCustomTemplates,
} from '@/data/templates'

interface ResumeFormatSelectorProps {
  id: string
  value: string
  onChange: (nextKey: string) => void
  compact?: boolean
}

export default function ResumeFormatSelector({
  id,
  value,
  onChange,
  compact = false,
}: ResumeFormatSelectorProps) {
  const [modalOpen, setModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'gallery' | 'preview'>('preview')
  const [modalCategory, setModalCategory] = useState<CategoryFilter>('all')
  const [thumbError, setThumbError] = useState(false)
  const [customTemplates, setCustomTemplates] = useState<TemplateCatalogItem[]>(
    () => getRegisteredCustomTemplates()
  )

  useEffect(() => {
    let cancelled = false
    templatesApi
      .list()
      .then((res) => {
        if (cancelled) return
        const items = res.data?.custom || []
        registerCustomTemplates(items)
        setCustomTemplates(items)
      })
      .catch(() => {
        // Keep bundled catalog when offline / in unit tests
      })
    return () => {
      cancelled = true
    }
  }, [])

  const selected = useMemo(
    () =>
      customTemplates.find((t) => t.key.toLowerCase() === value.toLowerCase()) ||
      getTemplateByKey(value) ||
      BUILT_IN_TEMPLATES[0],
    [customTemplates, value]
  )

  const openModal = (mode: 'gallery' | 'preview', category: CategoryFilter = 'all') => {
    setModalMode(mode)
    setModalCategory(category)
    setModalOpen(true)
  }

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label htmlFor={id} className="label mb-0">
          Resume Format
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            id={`${id}-preview-btn`}
            onClick={() => openModal('preview', 'all')}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--gf-accent)] hover:underline underline-offset-4"
          >
            <Eye className="w-3 h-3" />
            Preview
          </button>
          <span className="text-[var(--gf-line)] text-xs" aria-hidden="true">|</span>
          <button
            type="button"
            id={`${id}-your-templates-btn`}
            onClick={() => openModal('gallery', 'custom')}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--gf-accent)] hover:underline underline-offset-4"
          >
            <FolderHeart className="w-3 h-3" />
            Your Templates ({customTemplates.length})
          </button>
          <span className="text-[var(--gf-line)] text-xs" aria-hidden="true">|</span>
          <button
            type="button"
            id={`${id}-browse-btn`}
            onClick={() => openModal('gallery', 'all')}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--gf-text)] hover:text-[var(--gf-brand)] hover:underline underline-offset-4"
          >
            <LayoutGrid className="w-3 h-3" />
            Browse All ({ALL_RESUME_TEMPLATES.length + customTemplates.length})
          </button>
        </div>
      </div>

      <select
        id={id}
        className={`input ${compact ? 'text-xs' : ''}`}
        value={value}
        onChange={(e) => {
          setThumbError(false)
          onChange(e.target.value)
        }}
      >
        <optgroup label={`Your Templates (${customTemplates.length})`}>
          {customTemplates.length > 0 ? (
            customTemplates.map(({ key, label, tag }) => (
              <option key={key} value={key}>
                {label} (Your Template · {tag || 'Custom'})
              </option>
            ))
          ) : (
            <option value="" disabled>
              No custom templates yet — click Add Your Template
            </option>
          )}
        </optgroup>
        <optgroup label={`Built-in ATS Formats (${BUILT_IN_TEMPLATES.length})`}>
          {BUILT_IN_TEMPLATES.map(({ key, label, tag }) => (
            <option key={key} value={key}>
              {label} ({tag})
            </option>
          ))}
        </optgroup>
        {OVERLEAF_TEMPLATES.length > 0 && (
          <optgroup label={`Overleaf CV Templates (${OVERLEAF_TEMPLATES.length})`}>
            {OVERLEAF_TEMPLATES.map(({ key, label, page, top_pick }) => (
              <option key={key} value={key}>
                {label} {top_pick ? '(Top Pick · ' : '(Overleaf · '}p.{page})
              </option>
            ))}
          </optgroup>
        )}
      </select>

      {/* Selected Format Quick Preview Strip */}
      <div className="flex items-center gap-3 p-2.5 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-surface-soft)]">
        <button
          type="button"
          onClick={() => openModal('preview', 'all')}
          title="Click to preview this resume format"
          className="w-11 h-14 rounded border border-[var(--gf-line)] bg-white overflow-hidden flex-shrink-0 flex items-center justify-center hover:border-[var(--gf-accent)] transition-colors"
        >
          {(selected.source === 'overleaf' || selected.source === 'custom') && !thumbError ? (
            <img
              src={templatesApi.getPreviewImageUrl(selected)}
              alt={`${selected.label} thumbnail`}
              onError={() => setThumbError(true)}
              className="w-full h-full object-cover object-top"
            />
          ) : (
            <span className="text-[9px] font-mono font-semibold text-zinc-600 text-center px-1 leading-tight">
              {selected.tag}
            </span>
          )}
        </button>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-xs font-semibold text-[var(--gf-brand)] truncate">
              {selected.name || selected.label}
            </span>
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[var(--gf-paper)] border border-[var(--gf-line)] text-[var(--gf-muted)]">
              {selected.source === 'built_in'
                ? selected.tag
                : selected.source === 'custom'
                  ? `Your Template · ${selected.tag || 'Custom'}`
                  : `Overleaf p.${selected.page}`}
            </span>
          </div>
          <p className="text-[11px] text-[var(--gf-muted)] line-clamp-1 mt-0.5">
            {selected.description || 'Click Preview to inspect layout, PDF, and LaTeX source before building.'}
          </p>
        </div>

        <div className="flex items-center gap-1.5 flex-shrink-0">
          <button
            type="button"
            onClick={() => openModal('preview', 'all')}
            className="btn-secondary py-1.5 px-2.5 text-xs"
          >
            <Eye className="w-3.5 h-3.5" />
            Preview
          </button>
          <a
            href="/templates"
            title="Create a new LaTeX template from screenshot or text"
            className="btn-ghost py-1.5 px-2 text-xs"
          >
            <FilePlus2 className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Add</span>
          </a>
        </div>
      </div>

      <ResumeFormatPreviewModal
        open={modalOpen}
        selectedKey={value}
        initialMode={modalMode}
        initialCategory={modalCategory}
        onSelect={(nextKey) => {
          setThumbError(false)
          onChange(nextKey)
        }}
        onClose={() => setModalOpen(false)}
      />
    </div>
  )
}
