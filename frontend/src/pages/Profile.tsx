import { useEffect, useRef, useState } from 'react'
import { Check, ExternalLink, FileText, Github, Loader2, Save, Search, Upload } from 'lucide-react'
import toast from 'react-hot-toast'
import { profileApi } from '@/api/client'
import FormEditor from '@/components/editor/FormEditor'
import GitHubOAuthPanel from '@/components/profile/GitHubOAuthPanel'
import LinkedInConnectPanel from '@/components/profile/LinkedInConnectPanel'
import { useResumeStore, type ProjectEntry } from '@/store/useResumeStore'

interface GitHubRepository {
  name: string
  description: string
  url: string
  language: string
  topics: string[]
  stars: number
  fork: boolean
}

function extractUsername(value: string | undefined, platform: 'github' | 'linkedin') {
  if (!value) return ''
  const trimmed = value.trim().replace(/^@/, '')
  try {
    const url = new URL(trimmed.startsWith('http') ? trimmed : `https://${trimmed}`)
    if (platform === 'github' && url.hostname.endsWith('github.com')) {
      return url.pathname.split('/').filter(Boolean)[0] || ''
    }
    if (platform === 'linkedin' && url.hostname.endsWith('linkedin.com')) {
      const parts = url.pathname.split('/').filter(Boolean)
      const inIndex = parts.indexOf('in')
      return inIndex >= 0 ? parts[inIndex + 1] || '' : ''
    }
  } catch {
    return trimmed
  }
  return trimmed
}

function profileUrl(platform: 'github' | 'linkedin', username: string) {
  const cleanUsername = username.trim().replace(/^@/, '')
  if (!cleanUsername) return ''
  const baseUrl = platform === 'github' ? 'https://github.com/' : 'https://www.linkedin.com/in/'
  return `${baseUrl}${encodeURIComponent(cleanUsername)}`
}

function toProject(repo: GitHubRepository): ProjectEntry {
  const techStack = [repo.language, ...repo.topics].filter(Boolean).join(', ')
  return {
    name: repo.name,
    tech_stack: techStack,
    duration: '',
    bullets: repo.description ? [repo.description] : [],
    link: repo.url,
  }
}

export default function Profile() {
  const { resume, setResume, setField, setActiveTab, markClean } = useResumeStore()
  const projects = resume.projects
  const githubUsername = resume.github_username
  const [repositories, setRepositories] = useState<GitHubRepository[]>([])
  const [selectedUrls, setSelectedUrls] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [fetching, setFetching] = useState(false)
  const [saving, setSaving] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [useGroq, setUseGroq]     = useState(false)
  const [blankFields, setBlankFields] = useState<string[] | null>(null)
  const [parserUsed, setParserUsed] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const applyProfileData = (data: Record<string, any>) => {
    setResume({
      full_name: data.full_name || '',
      email: data.email || '',
      phone: data.phone || '',
      location: data.location || '',
      linkedin: data.linkedin || '',
      github: data.github || '',
      linkedin_username: data.linkedin_username || extractUsername(data.linkedin, 'linkedin'),
      github_username: data.github_username || extractUsername(data.github, 'github'),
      leetcode: data.leetcode || '',
      codeforces: data.codeforces || '',
      portfolio: data.portfolio || '',
      kaggle: data.kaggle || '',
      twitter: data.twitter || '',
      custom_links: data.custom_links || [],
      professional_summary: data.professional_summary || '',
      experience: data.experience || [],
      education: data.education || [],
      projects: data.projects || [],
      certifications: data.certifications || [],
      achievements: data.achievements || [],
      featured_posts: data.featured_posts || [],
      skills: data.skills || [],
      languages: data.languages || [],
    })
  }

  useEffect(() => {
    const loadProfile = async () => {
      try {
        const { data } = await profileApi.get()
        applyProfileData(data)
        setActiveTab('personal')
        markClean()
      } catch {
        toast.error('Failed to load your profile.')
      } finally {
        setLoading(false)
      }
    }
    loadProfile()
  }, [])

  const saveProfile = async (profileProjects = projects) => {
    const github = resume.github_username.trim().replace(/^@/, '')
    const linkedin = resume.linkedin_username.trim().replace(/^@/, '')
    await profileApi.update({
      github_username: github,
      github: resume.github || profileUrl('github', github),
      linkedin_username: linkedin,
      linkedin: resume.linkedin || profileUrl('linkedin', linkedin),
      full_name: resume.full_name,
      email: resume.email,
      phone: resume.phone,
      location: resume.location,
      leetcode: resume.leetcode,
      codeforces: resume.codeforces,
      portfolio: resume.portfolio,
      kaggle: resume.kaggle,
      twitter: resume.twitter,
      custom_links: resume.custom_links,
      professional_summary: resume.professional_summary,
      experience: resume.experience,
      education: resume.education,
      projects: profileProjects,
      certifications: resume.certifications,
      achievements: resume.achievements,
      featured_posts: resume.featured_posts,
      skills: resume.skills,
      languages: resume.languages,
    })
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      await saveProfile()
      markClean()
      toast.success('Profile saved. Your links and projects are ready for resume generation.')
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to save your profile.')
    } finally {
      setSaving(false)
    }
  }

  const handleFetchRepositories = async () => {
    const username = githubUsername.trim().replace(/^@/, '')
    if (!username) {
      toast.error('Enter your GitHub username first.')
      return
    }
    setFetching(true)
    setRepositories([])
    setSelectedUrls([])
    try {
      const { data } = await profileApi.githubRepos(username)
      setRepositories(data.repositories)
      if (data.repositories.length === 0) toast('No public repositories found.')
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Could not fetch GitHub repositories.')
    } finally {
      setFetching(false)
    }
  }

  const handleImportRepositories = async () => {
    const selected = repositories.filter((repo) => selectedUrls.includes(repo.url))
    const existingUrls = new Set(projects.map((project) => project.link).filter(Boolean))
    const newProjects = [...projects, ...selected.filter((repo) => !existingUrls.has(repo.url)).map(toProject)]
    setSaving(true)
    try {
      await saveProfile(newProjects)
      setField('projects', newProjects)
      markClean()
      setSelectedUrls([])
      toast.success(`${newProjects.length - projects.length} GitHub project${newProjects.length - projects.length === 1 ? '' : 's'} added to your profile.`)
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to import projects into your profile.')
    } finally {
      setSaving(false)
    }
  }

  const handleImportAuthorizedRepositories = async (
    authorizedRepos: Array<{
      name: string
      description: string
      url: string
      language: string
      topics: string[]
      stars: number
      fork: boolean
    }>
  ) => {
    const existingUrls = new Set(projects.map((project) => project.link).filter(Boolean))
    const addedProjects = authorizedRepos
      .filter((repo) => !existingUrls.has(repo.url))
      .map(toProject)
    const newProjects = [...projects, ...addedProjects]
    setSaving(true)
    try {
      await saveProfile(newProjects)
      setField('projects', newProjects)
      markClean()
      toast.success(
        `${addedProjects.length} GitHub project${addedProjects.length === 1 ? '' : 's'} added to your profile.`
      )
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to import projects into your profile.')
    } finally {
      setSaving(false)
    }
  }

  const handleUploadOldResume = async (file: File) => {
    const ok = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf') || file.name.toLowerCase().endsWith('.txt')
    if (!ok) {
      toast.error('Only PDF or .txt resume files are supported.')
      return
    }
    if (file.size > 5 * 1024 * 1024) {
      toast.error('File too large (max 5 MB).')
      return
    }

    setUploading(true)
    try {
      const { data } = await profileApi.parseResume(file, true, useGroq)
      const nextProfile = data.profile || data.parsed || {}
      applyProfileData(nextProfile)
      markClean()
      setBlankFields(Array.isArray(data.blank_fields) ? data.blank_fields : [])
      setParserUsed(typeof data.parser === 'string' ? data.parser : null)
      toast.success('Old resume imported and saved to your profile! Any missing fields are blank for manual entry.')
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to parse and import resume.')
    } finally {
      setUploading(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const toggleRepository = (url: string) => {
    setSelectedUrls((selected) => selected.includes(url)
      ? selected.filter((item) => item !== url)
      : [...selected, url])
  }

  if (loading) {
    return (
      <div className="app-page flex items-center justify-center">
        <Loader2 className="w-7 h-7 animate-spin text-zinc-500" />
      </div>
    )
  }

  return (
    <main className="app-page app-shell">
      <div className="app-frame">
        <div className="max-w-3xl mx-auto">
        <div className="mb-6 pb-5 border-b border-[var(--gf-line)] flex flex-wrap items-end justify-between gap-4">
          <div className="flex-1 min-w-[260px]">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--gf-accent)]">
              PROFILE
            </span>
            <h1 className="page-pixel-title text-2xl sm:text-3xl mt-1.5">
              Resume <span className="page-pixel-highlight">profile</span>
            </h1>
            <p className="text-sm text-[var(--gf-text)] mt-1.5">
              Edit your details or upload a resume to auto-fill.
            </p>
            <div className="mt-3 flex items-center justify-between gap-3 p-3 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-surface)] text-xs">
              <span className="flex items-center gap-2 text-[var(--gf-ink)]">
                <FileText className="w-3.5 h-3.5 text-emerald-500 flex-shrink-0" />
                <span>
                  AI-assisted PDF parsing
                </span>
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={useGroq}
                aria-label="AI-assisted PDF parsing"
                onClick={() => setUseGroq(!useGroq)}
                className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors duration-200 ${
                  useGroq ? 'bg-emerald-500' : 'bg-zinc-400 dark:bg-zinc-600'
                }`}
              >
                <span
                  className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform duration-200 ${
                    useGroq ? 'translate-x-5' : 'translate-x-0.5'
                  }`}
                />
              </button>
            </div>
          </div>
          <div>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.txt"
              className="hidden"
              data-testid="profile-resume-file-input"
              onChange={(e) => {
                const selected = e.target.files?.[0]
                if (selected) void handleUploadOldResume(selected)
              }}
            />
            <button
              id="profile-upload-resume-btn"
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="btn-secondary text-xs"
            >
              {uploading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              {uploading ? 'Importing Resume…' : 'Upload Resume'}
            </button>
          </div>
        </div>

        {blankFields !== null && (
          <div className="card p-4 mb-5 border-emerald-500/30 bg-emerald-500/5 text-xs space-y-1">
            <p className="font-semibold text-white">
              Resume imported directly into your saved profile.
              {parserUsed && (
                <span className="ml-2 font-mono text-[11px] font-normal text-zinc-400">
                  ({parserUsed})
                </span>
              )}
            </p>
            {blankFields.length > 0 ? (
              <p className="text-zinc-400">
                Left blank (not found in resume — add manually below):{' '}
                <span className="text-zinc-200">{blankFields.join(', ')}</span>
              </p>
            ) : (
              <p className="text-emerald-400">All profile sections were populated from your resume.</p>
            )}
          </div>
        )}

        <section className="card overflow-hidden">
          <FormEditor profileOnly />
        </section>

        <section className="card p-5 mt-5 space-y-4">
          <div>
            <h2 className="font-semibold text-white text-sm">Profile actions</h2>
            <p className="text-xs text-zinc-600 mt-1">
              Your saved profile is used for resume generation. You can still edit every field in the resume editor.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button onClick={handleSave} disabled={saving} className="btn-primary text-xs">
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
              Save Profile Details
            </button>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="btn-secondary text-xs"
            >
              {uploading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              Upload Resume
            </button>
            <button
              onClick={handleFetchRepositories}
              disabled={fetching || !githubUsername.trim()}
              className="btn-secondary text-xs"
            >
              {fetching ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
              <Github className="w-3.5 h-3.5" /> Fetch GitHub Repositories
            </button>
          </div>
          <p className="text-xs text-[var(--gf-muted)]">
            Save changes after editing tabs manually, or use Connect LinkedIn / Connect GitHub below to sync profile sections.
          </p>
        </section>

        <LinkedInConnectPanel
          initialLinkedinUrl={resume.linkedin}
          onProfileImported={(importedProfile) => {
            applyProfileData(importedProfile)
            markClean()
          }}
        />

        <GitHubOAuthPanel
          onImportRepositories={handleImportAuthorizedRepositories}
          importing={saving}
        />

        {repositories.length > 0 && (
          <section className="mt-6">
            <div className="flex items-center justify-between gap-3 mb-3">
              <div>
                <h2 className="font-semibold text-white text-sm">Public repositories</h2>
                <p className="text-xs text-zinc-600 mt-1">Select projects to add to your resume profile.</p>
              </div>
              <button
                onClick={handleImportRepositories}
                disabled={!selectedUrls.length || saving}
                className="btn-primary text-xs"
              >
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
                Import selected ({selectedUrls.length})
              </button>
            </div>
            <div className="space-y-2">
              {repositories.map((repo) => {
                const selected = selectedUrls.includes(repo.url)
                const alreadyAdded = projects.some((project) => project.link === repo.url)
                return (
                  <div
                    key={repo.url}
                    role="checkbox"
                    aria-checked={selected}
                    tabIndex={0}
                    onClick={() => toggleRepository(repo.url)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault()
                        toggleRepository(repo.url)
                      }
                    }}
                    className={`card w-full p-4 text-left flex items-start gap-3 transition-colors ${
                      selected ? 'border-violet-500/50 bg-violet-500/5' : 'hover:border-zinc-600'
                    }`}
                  >
                    <span className={`mt-0.5 w-4 h-4 rounded border flex items-center justify-center flex-shrink-0 ${
                      selected ? 'bg-violet-500 border-violet-500 text-white' : 'border-zinc-600'
                    }`}>
                      {selected && <Check className="w-3 h-3" />}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="text-sm font-medium text-white truncate">{repo.name}</span>
                        {repo.fork && <span className="text-[10px] text-zinc-600">fork</span>}
                        {alreadyAdded && <span className="text-[10px] text-emerald-500">in profile</span>}
                      </span>
                      {repo.description && <span className="block text-xs text-zinc-500 mt-1">{repo.description}</span>}
                      <span className="flex flex-wrap items-center gap-3 mt-2 text-[11px] text-zinc-600">
                        {repo.language && <span>{repo.language}</span>}
                        {repo.topics.slice(0, 4).map((topic) => <span key={topic}>{topic}</span>)}
                        <span>★ {repo.stars}</span>
                      </span>
                    </span>
                    <a
                      href={repo.url}
                      target="_blank"
                      rel="noreferrer"
                      onClick={(event) => event.stopPropagation()}
                      className="text-zinc-600 hover:text-white"
                      aria-label={`Open ${repo.name} on GitHub`}
                    >
                      <ExternalLink className="w-4 h-4" />
                    </a>
                  </div>
                )
              })}
            </div>
          </section>
        )}

        <p className="text-xs text-[var(--gf-muted)] mt-6">
          {projects.length} project{projects.length === 1 ? '' : 's'} currently saved in your profile and available to resume generation.
        </p>
        </div>
      </div>
    </main>
  )
}
