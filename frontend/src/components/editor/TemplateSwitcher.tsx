import { useEffect, useState } from 'react'
import clsx from 'clsx'
import { Eye, FolderHeart, LayoutGrid } from 'lucide-react'
import { templatesApi } from '@/api/client'
import { useResumeStore } from '@/store/useResumeStore'
import ResumeFormatPreviewModal, {
  type CategoryFilter,
} from '@/components/editor/ResumeFormatPreviewModal'
import { getTemplateByKey, registerCustomTemplates } from '@/data/templates'

export const RESUME_TEMPLATES = [
  { key: 'executive', label: 'Executive', tag: 'ATS' },
  { key: 'modern',    label: 'Modern',    tag: 'Tech' },
  { key: 'classic',   label: 'Classic',   tag: 'Academic' },
  { key: 'compact',   label: 'Compact',   tag: 'Senior' },
]

export default function TemplateSwitcher() {
  const { activeTemplate, setActiveTemplate } = useResumeStore()
  const [modalOpen, setModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'gallery' | 'preview'>('gallery')
  const [modalCategory, setModalCategory] = useState<CategoryFilter>('all')

  useEffect(() => {
    templatesApi
      .listCustom()
      .then((res) => {
        registerCustomTemplates(res.data?.templates || [])
      })
      .catch(() => {})
  }, [])

  const activeMeta = getTemplateByKey(activeTemplate)
  const isOverleaf = activeMeta?.source === 'overleaf'
  const isCustom = activeMeta?.source === 'custom' || activeTemplate.startsWith('custom-')

  return (
    <div className="flex items-center gap-1 flex-wrap">
      <span className="text-xs text-zinc-500 mr-1 font-mono">Template:</span>
      {RESUME_TEMPLATES.map(({ key, label, tag }) => (
        <button
          key={key}
          type="button"
          id={`template-${key}`}
          onClick={() => setActiveTemplate(key)}
          className={clsx(
            'flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-all',
            activeTemplate === key
              ? 'bg-white text-[#09090B] font-semibold'
              : 'text-zinc-500 hover:text-white hover:bg-white/5 border border-transparent hover:border-[#27272A]'
          )}
        >
          {label}
          <span className={clsx(
            'text-[9px] font-mono px-1 py-0.5 rounded',
            activeTemplate === key ? 'bg-black/10 text-[#09090B]' : 'text-zinc-600'
          )}>
            {tag}
          </span>
        </button>
      ))}

      {isOverleaf && activeMeta && (
        <span className="flex items-center gap-1 px-2 py-1 rounded-lg bg-white text-[#09090B] text-xs font-semibold">
          {activeMeta.label}
          <span className="text-[9px] font-mono px-1 py-0.5 rounded bg-black/10">
            p.{activeMeta.page}
          </span>
        </span>
      )}

      {isCustom && (
        <span className="flex items-center gap-1 px-2 py-1 rounded-lg bg-white text-[#09090B] text-xs font-semibold">
          {activeMeta?.label || 'Custom Template'}
          <span className="text-[9px] font-mono px-1 py-0.5 rounded bg-black/10">
            Yours
          </span>
        </span>
      )}

      <button
        type="button"
        onClick={() => {
          setModalMode('preview')
          setModalCategory('all')
          setModalOpen(true)
        }}
        className="flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs text-zinc-400 hover:text-white hover:bg-white/5 border border-transparent hover:border-[#27272A]"
        title="Preview active format"
      >
        <Eye className="w-3.5 h-3.5" />
        Preview
      </button>

      <button
        type="button"
        onClick={() => {
          setModalMode('gallery')
          setModalCategory('custom')
          setModalOpen(true)
        }}
        className="flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs text-zinc-400 hover:text-white hover:bg-white/5 border border-transparent hover:border-[#27272A]"
        title="Browse Your Templates with preview"
      >
        <FolderHeart className="w-3.5 h-3.5" />
        Your Templates
      </button>

      <button
        type="button"
        onClick={() => {
          setModalMode('gallery')
          setModalCategory('all')
          setModalOpen(true)
        }}
        className="flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs text-zinc-400 hover:text-white hover:bg-white/5 border border-transparent hover:border-[#27272A]"
        title="Browse Overleaf CV formats"
      >
        <LayoutGrid className="w-3.5 h-3.5" />
        Overleaf
      </button>

      <ResumeFormatPreviewModal
        open={modalOpen}
        selectedKey={activeTemplate}
        initialMode={modalMode}
        initialCategory={modalCategory}
        onSelect={(key) => setActiveTemplate(key)}
        onClose={() => setModalOpen(false)}
      />
    </div>
  )
}
