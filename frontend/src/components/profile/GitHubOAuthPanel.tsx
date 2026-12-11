import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ExternalLink,
  Eye,
  Github,
  KeyRound,
  Loader2,
  Lock,
  RefreshCw,
  ShieldCheck,
  Unplug,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  extractApiErrorMessage,
  githubOAuthApi,
  type GitHubAuthorizedRepo,
  type GitHubOAuthStatus,
  type GitHubRepoContextResponse,
  type SelectedGitHubRepo,
} from '@/api/client'
import { GITHUB_OAUTH_INTENT_KEY } from '@/pages/GitHubCallbackPage'

interface GitHubOAuthPanelProps {
  onImportRepositories?: (repos: GitHubAuthorizedRepo[]) => Promise<void> | void
  importing?: boolean
  onRedirect?: (authorizeUrl: string) => void
}

export default function GitHubOAuthPanel({
  onImportRepositories,
  importing = false,
  onRedirect,
}: GitHubOAuthPanelProps) {
  const [status, setStatus] = useState<GitHubOAuthStatus | null>(null)
  const [loadingStatus, setLoadingStatus] = useState(true)
  const [starting, setStarting] = useState(false)
  const [disconnecting, setDisconnecting] = useState(false)
  const [loadingRepos, setLoadingRepos] = useState(false)
  const [savingSelection, setSavingSelection] = useState(false)
  const [visibility, setVisibility] = useState<'all' | 'private' | 'public'>('all')
  const [repos, setRepos] = useState<GitHubAuthorizedRepo[]>([])
  const [selectedFullNames, setSelectedFullNames] = useState<string[]>([])
  const [repoError, setRepoError] = useState<string>('')
  const [missingPermissions, setMissingPermissions] = useState(false)
  const [previewingRepo, setPreviewingRepo] = useState<string | null>(null)
  const [contextPreview, setContextPreview] = useState<GitHubRepoContextResponse | null>(null)
  const [disconnectGuidance, setDisconnectGuidance] = useState<string>('')

  const loadStatus = useCallback(async () => {
    setLoadingStatus(true)
    try {
      const { data } = await githubOAuthApi.status()
      setStatus(data)
      setSelectedFullNames((data.selected_repos || []).map((r) => r.full_name))
    } catch {
      // Leave null when endpoint is unavailable in isolated unit tests
      setStatus(null)
    } finally {
      setLoadingStatus(false)
    }
  }, [])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  const handleConnect = async () => {
    setStarting(true)
    setRepoError('')
    setDisconnectGuidance('')
    try {
      const redirectUri = `${window.location.origin}/auth/github/callback`
      const { data } = await githubOAuthApi.start(redirectUri, '/profile')
      window.sessionStorage.setItem(GITHUB_OAUTH_INTENT_KEY, 'connect_repos')
      if (onRedirect) {
        onRedirect(data.authorize_url)
      } else {
        window.location.assign(data.authorize_url)
      }
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Could not start GitHub authorization.'))
      setStarting(false)
    }
  }

  const handleFetchAuthorizedRepos = async (nextVisibility = visibility) => {
    setLoadingRepos(true)
    setRepoError('')
    setMissingPermissions(false)
    setContextPreview(null)
    try {
      const { data } = await githubOAuthApi.repos(nextVisibility)
      setRepos(data.repositories)
      setMissingPermissions(Boolean(data.missing_permissions))
      if (data.warning) setRepoError(data.warning)
      if (data.repositories.length === 0 && !data.warning) {
        toast('No repositories matched this filter.')
      }
    } catch (err: unknown) {
      const message = extractApiErrorMessage(err, 'Could not fetch authorized GitHub repositories.')
      setRepoError(message)
      toast.error(message)
      await loadStatus()
    } finally {
      setLoadingRepos(false)
    }
  }

  const toggleRepoSelection = (fullName: string) => {
    setSelectedFullNames((prev) =>
      prev.includes(fullName)
        ? prev.filter((item) => item !== fullName)
        : [...prev, fullName]
    )
  }

  const handleSaveSelectedForResume = async () => {
    setSavingSelection(true)
    setRepoError('')
    try {
      const byName = new Map(repos.map((r) => [r.full_name, r]))
      const existingByName = new Map((status?.selected_repos || []).map((r) => [r.full_name, r]))
      const payload: SelectedGitHubRepo[] = selectedFullNames.map((fullName) => {
        const fetched = byName.get(fullName)
        if (fetched) {
          return {
            full_name: fetched.full_name,
            name: fetched.name,
            private: fetched.private,
            url: fetched.url,
            description: fetched.description,
            language: fetched.language,
            topics: fetched.topics,
            stars: fetched.stars,
          }
        }
        const saved = existingByName.get(fullName)
        return (
          saved || {
            full_name: fullName,
            name: fullName.split('/').pop() || fullName,
            private: true,
            url: `https://github.com/${fullName}`,
          }
        )
      })
      const { data } = await githubOAuthApi.selectRepos(payload)
      setStatus(data)
      toast.success(
        `${data.selected_repos.length} authorized repositor${data.selected_repos.length === 1 ? 'y' : 'ies'} saved for resume context.`
      )
    } catch (err: unknown) {
      const message = extractApiErrorMessage(err, 'Failed to save selected repositories.')
      setRepoError(message)
      toast.error(message)
    } finally {
      setSavingSelection(false)
    }
  }

  const handlePreviewContext = async (fullName: string) => {
    setPreviewingRepo(fullName)
    setRepoError('')
    try {
      const { data } = await githubOAuthApi.previewContext(fullName)
      setContextPreview(data)
    } catch (err: unknown) {
      const message = extractApiErrorMessage(err, `Could not inspect '${fullName}'.`)
      setRepoError(message)
      toast.error(message)
      await loadStatus()
    } finally {
      setPreviewingRepo(null)
    }
  }

  const handleDisconnect = async () => {
    setDisconnecting(true)
    setRepoError('')
    try {
      const { data } = await githubOAuthApi.disconnect()
      setRepos([])
      setSelectedFullNames([])
      setContextPreview(null)
      setDisconnectGuidance(data.message)
      toast.success('GitHub disconnected and encrypted token removed.')
      await loadStatus()
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Failed to disconnect GitHub.'))
    } finally {
      setDisconnecting(false)
    }
  }

  const isConnected = Boolean(status?.connected)
  const isRevoked = status?.status === 'revoked'
  const isInsufficient = status?.status === 'insufficient_scope' || missingPermissions

  return (
    <section
      className="card p-5 mt-5 space-y-4"
      aria-labelledby="github-oauth-heading"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <Github className="w-4 h-4 text-white" />
            <h2 id="github-oauth-heading" className="font-semibold text-white text-sm">
              GitHub OAuth (Private &amp; Public Repositories)
            </h2>
            {loadingStatus ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-zinc-500" />
            ) : isConnected && !isInsufficient ? (
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 text-emerald-300">
                Connected @{status?.github_login}
              </span>
            ) : isRevoked ? (
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full border border-red-500/30 bg-red-500/10 text-red-300">
                Authorization revoked
              </span>
            ) : isInsufficient ? (
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full border border-amber-500/30 bg-amber-500/10 text-amber-300">
                Missing private repo scope
              </span>
            ) : (
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full border border-white/10 bg-white/5 text-zinc-400">
                Not connected
              </span>
            )}
          </div>
          <p className="text-xs text-zinc-500 mt-1 leading-relaxed">
            Explicitly authorize Resume Builder to list and read private repositories you choose for resume context.
            Connecting does not import or analyze every repository by default.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {(!isConnected || isRevoked || isInsufficient) && (
            <button
              id="github-oauth-connect-btn"
              type="button"
              onClick={handleConnect}
              disabled={starting || status?.oauth_configured === false}
              className="btn-primary text-xs"
            >
              {starting ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Github className="w-3.5 h-3.5" />
              )}
              {isRevoked || isInsufficient
                ? 'Reconnect GitHub'
                : 'Connect GitHub'}
            </button>
          )}
          {isConnected && (
            <button
              id="github-oauth-disconnect-btn"
              type="button"
              onClick={handleDisconnect}
              disabled={disconnecting}
              className="btn-secondary text-xs text-red-300 hover:text-red-200 border-red-500/20"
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
      </div>

      {/* Scope & Token Handling Disclosure */}
      <div className="p-3 rounded-lg border border-white/10 bg-white/[0.03] text-xs space-y-1.5">
        <div className="flex items-center gap-2 text-zinc-300 font-medium">
          <ShieldCheck className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" />
          <span>Minimum OAuth Permissions &amp; Retention</span>
        </div>
        <p className="text-zinc-400 leading-relaxed">
          Sign-in requests <span className="font-mono text-zinc-200">read:user, user:email</span> only.
          Connecting repositories requests <span className="font-mono text-zinc-200">repo</span> (GitHub OAuth&apos;s
          minimum scope for private repository read access). Your OAuth token is encrypted at rest using the project&apos;s
          authenticated secret storage and is never exposed in client code, logs, or generated resumes.
        </p>
        {status?.oauth_configured === false && (
          <p className="text-amber-300">
            Server OAuth credentials are not configured (<span className="font-mono">GITHUB_CLIENT_ID</span> /{' '}
            <span className="font-mono">GITHUB_CLIENT_SECRET</span>). Public username repository fetching below still works.
          </p>
        )}
      </div>

      {/* Revoked / Missing Scope / API Errors */}
      {(status?.status_reason || repoError) && (
        <div className="p-3 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs text-amber-200 flex items-start gap-2.5">
          <AlertTriangle className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
          <div className="space-y-1">
            <p className="font-medium">{repoError || status?.status_reason}</p>
            <p className="text-amber-300/80">
              Public-repository fetching by username remains available below.
            </p>
          </div>
        </div>
      )}

      {disconnectGuidance && (
        <div className="p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5 text-xs text-zinc-300 space-y-1">
          <p>{disconnectGuidance}</p>
          <a
            href={status?.revocation_url || 'https://github.com/settings/applications'}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-emerald-400 hover:underline"
          >
            Manage authorized OAuth apps on GitHub <ExternalLink className="w-3 h-3" />
          </a>
        </div>
      )}

      {/* Connected Metadata & Controls */}
      {isConnected && status && (
        <div className="space-y-4 pt-1">
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
            <div className="flex flex-wrap items-center gap-3">
              {status.masked_token && (
                <span className="inline-flex items-center gap-1.5 font-mono px-2 py-0.5 rounded border border-white/10 bg-white/5 text-zinc-300">
                  <KeyRound className="w-3 h-3 text-zinc-400" />
                  {status.masked_token}
                </span>
              )}
              <span>
                Scopes:{' '}
                <span className="font-mono text-zinc-200">
                  {status.granted_scopes.length > 0
                    ? status.granted_scopes.join(', ')
                    : 'fine-grained'}
                </span>
              </span>
              <span>
                Selected for resume context:{' '}
                <span className="font-mono text-white">{status.selected_repos.length}</span>
              </span>
            </div>

            <a
              href={status.revocation_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-zinc-400 hover:text-white underline underline-offset-4"
            >
              Revoke in GitHub Settings <ExternalLink className="w-3 h-3" />
            </a>
          </div>

          {/* Fetch Authorized Repos Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <label htmlFor="github-visibility-filter" className="text-xs text-zinc-400">
                Visibility:
              </label>
              <select
                id="github-visibility-filter"
                value={visibility}
                onChange={(e) => {
                  const next = e.target.value as 'all' | 'private' | 'public'
                  setVisibility(next)
                }}
                className="input py-1.5 px-2.5 text-xs w-auto"
              >
                <option value="all">All authorized</option>
                <option value="private">Private only</option>
                <option value="public">Public only</option>
              </select>
              <button
                id="fetch-authorized-repos-btn"
                type="button"
                onClick={() => void handleFetchAuthorizedRepos(visibility)}
                disabled={loadingRepos}
                className="btn-secondary text-xs"
              >
                {loadingRepos ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="w-3.5 h-3.5" />
                )}
                Fetch Authorized Repositories
              </button>
            </div>

            {repos.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  id="save-authorized-repos-btn"
                  type="button"
                  onClick={handleSaveSelectedForResume}
                  disabled={savingSelection}
                  className="btn-primary text-xs"
                >
                  {savingSelection ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Check className="w-3.5 h-3.5" />
                  )}
                  Save for Resume Context ({selectedFullNames.length})
                </button>
                {onImportRepositories && (
                  <button
                    type="button"
                    onClick={() =>
                      void onImportRepositories(
                        repos.filter((r) => selectedFullNames.includes(r.full_name))
                      )
                    }
                    disabled={importing || selectedFullNames.length === 0}
                    className="btn-secondary text-xs"
                  >
                    Import to Profile Projects
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Authorized Repositories List */}
          {repos.length > 0 && (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
              {repos.map((repo) => {
                const checked = selectedFullNames.includes(repo.full_name)
                return (
                  <div
                    key={repo.full_name}
                    className={`p-3 rounded-lg border flex items-start gap-3 transition-colors ${
                      checked
                        ? 'border-emerald-500/40 bg-emerald-500/5'
                        : 'border-white/10 bg-white/[0.02] hover:border-white/20'
                    }`}
                  >
                    <input
                      type="checkbox"
                      aria-label={`Select ${repo.full_name}`}
                      checked={checked}
                      onChange={() => toggleRepoSelection(repo.full_name)}
                      className="mt-1 accent-emerald-500"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-medium text-white truncate">
                          {repo.full_name}
                        </span>
                        {repo.private ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded bg-violet-500/15 text-violet-300 border border-violet-500/30">
                            <Lock className="w-2.5 h-2.5" /> Private
                          </span>
                        ) : (
                          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/5 text-zinc-400 border border-white/10">
                            Public
                          </span>
                        )}
                        {repo.fork && (
                          <span className="text-[10px] text-zinc-600">fork</span>
                        )}
                      </div>
                      {repo.description && (
                        <p className="text-xs text-zinc-400 mt-1">{repo.description}</p>
                      )}
                      <div className="flex flex-wrap items-center gap-3 mt-1.5 text-[11px] text-zinc-500">
                        {repo.language && <span>{repo.language}</span>}
                        <span>★ {repo.stars}</span>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 flex-shrink-0">
                      <button
                        type="button"
                        onClick={() => void handlePreviewContext(repo.full_name)}
                        disabled={previewingRepo === repo.full_name}
                        className="btn-ghost text-[11px] px-2 py-1"
                        title="Preview ephemeral sanitized context used for resume generation"
                      >
                        {previewingRepo === repo.full_name ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <Eye className="w-3 h-3" />
                        )}
                        Context
                      </button>
                      <a
                        href={repo.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-zinc-500 hover:text-white"
                        aria-label={`Open ${repo.full_name} on GitHub`}
                      >
                        <ExternalLink className="w-3.5 h-3.5" />
                      </a>
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          {/* Ephemeral Context Preview */}
          {contextPreview && (
            <div className="p-3.5 rounded-lg border border-violet-500/30 bg-violet-500/5 text-xs space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-white">
                  Ephemeral Resume Context: {contextPreview.full_name}
                </span>
                <span className="text-[10px] font-mono text-violet-300">
                  Not retained in DB
                </span>
              </div>
              {contextPreview.languages.length > 0 && (
                <p className="text-zinc-400">
                  Languages: <span className="text-zinc-200">{contextPreview.languages.join(', ')}</span>
                </p>
              )}
              <p className="text-zinc-300 leading-relaxed">
                {contextPreview.context_summary || 'No README or description text available.'}
              </p>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
