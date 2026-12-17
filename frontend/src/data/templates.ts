import type { TemplateCatalogItem } from '@/api/client'
import rawOverleafTemplates from '@/data/overleafTemplates.json'

export const BUILT_IN_TEMPLATES: TemplateCatalogItem[] = [
  {
    key: 'executive',
    label: 'Executive',
    name: 'Executive Monochrome',
    tag: 'ATS',
    description: "ATS gold standard — single column, Jake's Resume inspired. Best for corporate & engineering roles.",
    source: 'built_in',
    page: 0,
    author: 'BuildCV',
    license: 'MIT',
    documentclass: 'article',
    top_pick: true,
    tags: ['ATS', 'Single-Column', 'Engineering'],
    has_latex: true,
  },
  {
    key: 'modern',
    label: 'Modern',
    name: 'Modern Tech Minimal',
    tag: 'Tech',
    description: 'Clean layout with monospace metadata. Ideal for tech & startup roles.',
    source: 'built_in',
    page: 0,
    author: 'BuildCV',
    license: 'MIT',
    documentclass: 'article',
    top_pick: true,
    tags: ['Minimal', 'Tech', 'Startup'],
    has_latex: true,
  },
  {
    key: 'classic',
    label: 'Classic',
    name: 'Classic Serif Academic',
    tag: 'Academic',
    description: 'Traditional Harvard/Ivy-style layout. Perfect for research, academia, and finance.',
    source: 'built_in',
    page: 0,
    author: 'BuildCV',
    license: 'MIT',
    documentclass: 'article',
    top_pick: true,
    tags: ['Academic', 'Serif', 'Research'],
    has_latex: true,
  },
  {
    key: 'compact',
    label: 'Compact',
    name: 'Compact Two-Column',
    tag: 'Senior',
    description: 'High-density layout for senior engineers with extensive experience.',
    source: 'built_in',
    page: 0,
    author: 'BuildCV',
    license: 'MIT',
    documentclass: 'article',
    top_pick: false,
    tags: ['Two-Column', 'Senior', 'High-Density'],
    has_latex: true,
  },
]

export const OVERLEAF_TEMPLATES: TemplateCatalogItem[] = (
  rawOverleafTemplates as TemplateCatalogItem[]
).map((item) => ({
  ...item,
  source: 'overleaf' as const,
}))

export const ALL_RESUME_TEMPLATES: TemplateCatalogItem[] = [
  ...BUILT_IN_TEMPLATES,
  ...OVERLEAF_TEMPLATES,
]

const TEMPLATE_INDEX = new Map<string, TemplateCatalogItem>(
  ALL_RESUME_TEMPLATES.map((tpl) => [tpl.key.toLowerCase(), tpl])
)

const CUSTOM_TEMPLATE_INDEX = new Map<string, TemplateCatalogItem>()

export function registerCustomTemplates(items: TemplateCatalogItem[]): void {
  for (const item of items) {
    if (item?.key) {
      CUSTOM_TEMPLATE_INDEX.set(item.key.trim().toLowerCase(), item)
    }
  }
}

export function unregisterCustomTemplate(key: string): void {
  if (!key) return
  CUSTOM_TEMPLATE_INDEX.delete(key.trim().toLowerCase())
}

export function getRegisteredCustomTemplates(): TemplateCatalogItem[] {
  return Array.from(CUSTOM_TEMPLATE_INDEX.values())
}

export function getTemplateByKey(key?: string | null): TemplateCatalogItem | undefined {
  if (!key) return undefined
  const normalized = key.trim().toLowerCase()
  return CUSTOM_TEMPLATE_INDEX.get(normalized) || TEMPLATE_INDEX.get(normalized)
}

export function getTemplateDisplayLabel(key?: string | null): string {
  if (!key) return 'Executive (ATS)'
  const tpl = getTemplateByKey(key)
  if (!tpl) return key.startsWith('custom-') ? 'Custom Template' : key
  if (tpl.source === 'custom') return `${tpl.label} (Your Template)`
  return tpl.source === 'built_in' ? `${tpl.label} (${tpl.tag})` : tpl.label
}
