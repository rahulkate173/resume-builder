import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Linkedin,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Unplug,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  extractApiErrorMessage,
  profileApi,
  type LinkedInScrapeResponse,
  type LinkedInSyncStatus,
} from '@/api/client'

interface LinkedInConnectPanelProps {
  initialLinkedinUrl?: string
  onProfileImported?: (profileData: Record<string, unknown>) => void
}

const SUMMARY_LABELS: Array<[string, string]> = [
  ['experience', 'Experience'],
  ['education', 'Education'],
  ['projects', 'Projects'],
  ['certifications', 'Certifications'],
  ['achievements', 'Achievements'],
  ['skills', 'Skills'],
  ['featured_posts', 'Featured Posts'],
]

export default function LinkedInConnectPanel({
  initialLinkedinUrl = '',
  onProfileImported,
}: LinkedInConnectPanelProps) {
  const [status, setStatus] = useState<LinkedInSyncStatus | null>(null)
  const [loadingStatus, setLoadingStatus] = useState(true)
  const [linkedinUrl, setLinkedinUrl] = useState(initialLinkedinUrl)
  const [forceRefresh, setForceRefresh] = useState(false)
  const [scraping, setScraping] = useState(false)
  const [disconnecting, setDisconnecting] = useState(false)
  const [errorMessage, setErrorMessage] = useState('')
  const [lastResult, setLastResult] = useState<LinkedInScrapeResponse | null>(null)

  useEffect(() => {
    if (initialLinkedinUrl && !linkedinUrl) {
      setLinkedinUrl(initialLinkedinUrl)
    }
  }, [initialLinkedinUrl, linkedinUrl])

  const loadStatus = useCallback(async () => {
    setLoadingStatus(true)
    try {
      const { data } = await profileApi.linkedinStatus()
      setStatus(data)
      if (data.linkedin) {
        setLinkedinUrl((prev) => prev || data.linkedin)
      }
    } catch {
      setStatus(null)
    } finally {
      setLoadingStatus(false)
    }
  }, [])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  const handleConnectLinkedIn = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = linkedinUrl.trim()
    if (!trimmed) {
      toast.error('Enter your LinkedIn profile URL (e.g. https://www.linkedin.com/in/username).')
      return
    }

    setScraping(true)
    setErrorMessage('')
    try {
      const { data } = await profileApi.linkedinScrape({
        linkedin_url: trimmed,
        apply: true,
        merge: true,
        force_refresh: forceRefresh,
      })
      setLastResult(data)
      setLinkedinUrl(data.linkedin_url)
      setStatus((prev) => ({
        configured: prev?.configured ?? true,
        connected: true,
        linkedin: data.linkedin_url,
        linkedin_username: data.linkedin_username,
        synced_at: data.synced_at,
        import_counts: data.counts,
      }))
      if (data.profile && onProfileImported) {
        onProfileImported(data.profile)
      }
      toast.success(
        `LinkedIn profile imported${data.cached ? ' (cached)' : ''} — resume sections updated!`
      )
    } catch (err: unknown) {
      const message = extractApiErrorMessage(err, 'Could not import LinkedIn profile.')
      setErrorMessage(message)
      toast.error(message)
    } finally {
      setScraping(false)
    }
  }

  const handleDisconnect = async () => {
    setDisconnecting(true)
    try {
      await profileApi.linkedinDisconnect()
      setStatus((prev) =>
        prev
          ? {
              ...prev,
              connected: false,
              synced_at: null,
              import_counts: {},
            }
          : null
      )
      setLastResult(null)
      toast.success('LinkedIn sync disconnected. Your saved resume sections remain intact.')
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Failed to disconnect LinkedIn.'))
    } finally {
      setDisconnecting(false)
    }
  }

  const importCounts = lastResult?.counts || status?.import_counts || {}
  const hasCounts = Object.values(importCounts).some((count) => Number(count) > 0)

  return (
    <section className="card p-5 mt-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Linkedin className="w-4 h-4 text-sky-400" />
            <h2 className="font-semibold text-[var(--gf-brand)] text-sm">
              LinkedIn Profile Sync (Resume Import)
            </h2>
            {loadingStatus ? (
              <span className="text-[11px] font-mono text-[var(--gf-muted)]">Checking…</span>
            ) : status?.connected ? (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/30">
                <CheckCircle2 className="w-3 h-3" />
                Connected @{status.linkedin_username}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-[var(--gf-surface-soft)] text-[var(--gf-muted)] border border-[var(--gf-line)]">
                Not connected
              </span>
            )}
          </div>
          <p className="text-xs text-[var(--gf-text)] mt-1">
            Paste your public LinkedIn profile URL to import Experience, Education, Projects, Skills,
            Certifications, Achievements, and Featured Posts directly into your resume profile.
          </p>
        </div>

        {status?.connected && (
          <button
            type="button"
            onClick={handleDisconnect}
            disabled={disconnecting || scraping}
            className="btn-secondary text-xs text-red-400 border-red-500/30 hover:bg-red-500/10"
          >
            {disconnecting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Unplug className="w-3.5 h-3.5" />
            )}
            Disconnect
          </button>
        )}
      </div>

      <form onSubmit={handleConnectLinkedIn} className="space-y-3">
        <div>
          <label htmlFor="linkedin-connect-url" className="label">
            LinkedIn Profile URL
          </label>
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              id="linkedin-connect-url"
              type="text"
              className="input flex-1"
              placeholder="https://www.linkedin.com/in/your-username"
              value={linkedinUrl}
              onChange={(e) => setLinkedinUrl(e.target.value)}
              disabled={scraping}
            />
            <button
              id="connect-linkedin-btn"
              type="submit"
              disabled={scraping || status?.configured === false}
              className="btn-primary text-xs justify-center shrink-0 disabled:opacity-50"
            >
              {scraping ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : status?.connected ? (
                <RefreshCw className="w-3.5 h-3.5" />
              ) : (
                <Linkedin className="w-3.5 h-3.5" />
              )}
              {scraping
                ? 'Importing LinkedIn…'
                : status?.connected
                  ? 'Re-sync LinkedIn'
                  : 'Connect LinkedIn'}
            </button>
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-xs text-[var(--gf-muted)] cursor-pointer select-none">
          <input
            type="checkbox"
            checked={forceRefresh}
            onChange={(e) => setForceRefresh(e.target.checked)}
            className="rounded border-[var(--gf-line)]"
          />
          Bypass cache and fetch latest LinkedIn profile
        </label>
      </form>

      {status?.configured === false && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-300 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <div>
            LinkedIn scraper is disabled because <code className="font-mono">APIFY_TOKEN</code> is not
            configured in <code className="font-mono">backend/.env</code> or{' '}
            <code className="font-mono">linkedin_scraper/.env</code>.
          </div>
        </div>
      )}

      {errorMessage && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-300 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{errorMessage}</span>
        </div>
      )}

      {hasCounts && (
        <div className="rounded-lg border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] p-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-medium text-[var(--gf-brand)]">
              Synced resume sections
            </span>
            {status?.linkedin && (
              <a
                href={status.linkedin}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[11px] text-[var(--gf-accent)] hover:underline"
              >
                View profile <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {SUMMARY_LABELS.map(([key, label]) => (
              <span
                key={key}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-[var(--gf-line)] bg-[var(--gf-surface)] text-[11px] text-[var(--gf-text)]"
              >
                <span className="font-mono font-semibold text-[var(--gf-brand)]">
                  {importCounts[key] ?? 0}
                </span>
                {label}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="rounded-lg border border-[var(--gf-line)] bg-[var(--gf-surface-soft)] p-3 text-xs text-[var(--gf-text)] flex items-start gap-2">
        <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
        <p className="leading-relaxed">
          No LinkedIn login or password is required. Only resume-relevant data (experience,
          education, projects, skills, certifications, achievements, and featured posts) is imported
          and merged into your profile; connections, followers, and feed recommendations are ignored.
        </p>
      </div>
    </section>
  )
}
