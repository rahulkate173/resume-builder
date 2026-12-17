import { useResumeStore } from '@/store/useResumeStore'
import ExecutiveMonochrome from '@/components/templates/ExecutiveMonochrome'
import ModernTechMinimal from '@/components/templates/ModernTechMinimal'
import ClassicSerifAcademic from '@/components/templates/ClassicSerifAcademic'
import CompactTwoColumn from '@/components/templates/CompactTwoColumn'
import { getTemplateByKey } from '@/data/templates'

const TEMPLATE_MAP: Record<string, React.ComponentType> = {
  executive: ExecutiveMonochrome,
  modern:    ModernTechMinimal,
  classic:   ClassicSerifAcademic,
  compact:   CompactTwoColumn,
}

function resolveCompatibleTemplate(activeTemplate: string): React.ComponentType {
  if (TEMPLATE_MAP[activeTemplate]) return TEMPLATE_MAP[activeTemplate]
  const meta = getTemplateByKey(activeTemplate)
  const hay = `${meta?.label || ''} ${meta?.description || ''} ${meta?.documentclass || ''}`.toLowerCase()
  if (/academic|serif|harvard|phd|research|publication/.test(hay)) return ClassicSerifAcademic
  if (/two[- ]column|sidebar|altacv|twenty|hipster|paracol|multicol/.test(hay)) return CompactTwoColumn
  if (/minimal|modern|tech|developer/.test(hay)) return ModernTechMinimal
  return ExecutiveMonochrome
}

export default function ResumePreview() {
  const { activeTemplate } = useResumeStore()
  const Template = resolveCompatibleTemplate(activeTemplate)
  const activeMeta = getTemplateByKey(activeTemplate)

  return (
    <div
      className="a4-preview shadow-2xl font-serif"
      style={{ fontFamily: "'Merriweather', Georgia, serif" }}
    >
      {activeMeta?.source === 'overleaf' && (
        <div className="bg-blue-50 border-b border-blue-200 text-blue-900 px-4 py-1.5 text-[11px] font-sans flex items-center justify-between">
          <span>
            Overleaf Format Selected: <strong>{activeMeta.label}</strong> (Page {activeMeta.page})
          </span>
          <span className="font-mono text-[10px]">Generate Resume for full LaTeX/PDF</span>
        </div>
      )}
      {(activeMeta?.source === 'custom' || activeTemplate.startsWith('custom-')) && (
        <div className="bg-emerald-50 border-b border-emerald-200 text-emerald-900 px-4 py-1.5 text-[11px] font-sans flex items-center justify-between">
          <span>
            Your Template Selected: <strong>{activeMeta?.label || activeTemplate}</strong>
          </span>
          <span className="font-mono text-[10px]">Generate Resume for full LaTeX/PDF</span>
        </div>
      )}
      <Template />
    </div>
  )
}
