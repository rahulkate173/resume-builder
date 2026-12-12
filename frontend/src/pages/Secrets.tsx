import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Pencil,
  RotateCcw,
  Save,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  secretsApi,
  type GeminiSecretStatus,
  type GroqSecretStatus,
  type ObservabilityData,
} from '@/api/client'
import ObservabilityCharts from '@/components/secrets/ObservabilityCharts'

// Model options offered to the user. The persisted value (if any) is read from
// the backend secret status and pre-selected in each dropdown.
const GEMINI_MODELS: string[] = [
  'gemini-3.5-flash',
  'gemini-3.5-flash-lite',
  'gemini-3.0-flash',
  'gemini-3.6-flash',
]

const GROQ_MODELS: string[] = [
  'qwen/qwen3.8-27b',
  'meta-llama/llama-prompt-guard-2-86m',
  'llama-3.1-8b-instant',
  'llama-3.1-70b-versatile',
  'mixtral-8x7b-32768',
  'gemma2-9b-it',
]

export default function Secrets() {
  const [secret, setSecret] = useState<GeminiSecretStatus | null>(null)
  const [groqSecret, setGroqSecret] = useState<GroqSecretStatus | null>(null)
  const [observability, setObservability] = useState<ObservabilityData | null>(null)
  const [scope, setScope] = useState<'all' | 'current'>('all')
  const [loading, setLoading] = useState(true)
  const [obsLoading, setObsLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(false)

  // Groq key state
  const [groqSaving, setGroqSaving] = useState(false)
  const [groqEditing, setGroqEditing] = useState(false)
  const [groqApiKeyInput, setGroqApiKeyInput] = useState('')
  const [groqLabelInput, setGroqLabelInput] = useState('Primary Groq Key')
  const [groqShowKey, setGroqShowKey] = useState(false)

  // Model selection state (defaulted from backend on load)
  const [geminiModel, setGeminiModel] = useState<string>('')
  const [groqModel, setGroqModel] = useState<string>('')

  const [apiKeyInput, setApiKeyInput] = useState('')
  const [labelInput, setLabelInput] = useState('Primary Gemini Key')
  const [limitInput, setLimitInput] = useState('250000')
  const [showKey, setShowKey] = useState(false)

  const loadGroq = useCallback(async () => {
    try {
      const groqRes = await secretsApi.getGroq()
      setGroqSecret(groqRes.data)
      setGroqModel(groqRes.data.model || GROQ_MODELS[0])
    } catch {
      // Groq key not configured yet (or endpoint unavailable); leave as empty.
      setGroqSecret(null)
      setGroqModel(GROQ_MODELS[0])
    }
  }, [])

  const loadData = useCallback(async (selectedScope = scope) => {
    setObsLoading(true)
    try {
      const [secretRes, obsRes] = await Promise.all([
        secretsApi.getGemini(),
        secretsApi.getObservability(selectedScope),
      ])
      setSecret(secretRes.data)
      setObservability(obsRes.data)
      setGeminiModel(secretRes.data.model || GEMINI_MODELS[0])
      if (secretRes.data.has_key) {
        setLabelInput(secretRes.data.label || 'Primary Gemini Key')
        setLimitInput(String(secretRes.data.free_tier_token_limit || 250000))
      } else {
        setEditing(true)
      }
    } catch {
      toast.error('Failed to load Secrets & Observability.')
    } finally {
      setLoading(false)
      setObsLoading(false)
    }
    // Groq is fetched independently so a missing Groq key/endpoint never blocks Gemini.
    await loadGroq()
  }, [scope])

  useEffect(() => {
    void loadData(scope)
  }, [scope])

  // ── Gemini model selection ──────────────────────────────────────────────

  const handleGeminiModelChange = async (e: React.ChangeEvent<HTMLSelectElement>) => {
    const model = e.target.value
    setGeminiModel(model)
    setSaving(true)
    try {
      await secretsApi.updateGemini({ model })
      toast.success('Gemini model updated')
      await loadData(scope)
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to update Gemini model.')
    } finally {
      setSaving(false)
    }
  }

  // ── Gemini key CRUD ─────────────────────────────────────────────────────

  const handleSaveKey = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmedKey = apiKeyInput.trim()
    const parsedLimit = Math.max(100, Number.parseInt(limitInput, 10) || 250000)

    if (!secret?.has_key && trimmedKey.length < 10) {
      toast.error('Enter a valid Gemini API key (at least 10 characters).')
      return
    }
    if (trimmedKey && trimmedKey.length < 10) {
      toast.error('New Gemini API key must be at least 10 characters.')
      return
    }

    setSaving(true)
    try {
      let resp
      if (trimmedKey) {
        resp = await secretsApi.saveGemini({
          api_key: trimmedKey,
          label: labelInput.trim() || 'Primary Gemini Key',
          model: geminiModel || undefined,
          free_tier_token_limit: parsedLimit,
        })
        toast.success(
          secret?.has_key
            ? 'New Gemini API key saved! Ready to run again.'
            : 'Gemini API key saved and active for all AI models.'
        )
      } else {
        resp = await secretsApi.updateGemini({
          label: labelInput.trim() || 'Primary Gemini Key',
          model: geminiModel || undefined,
          free_tier_token_limit: parsedLimit,
        })
        toast.success('Key settings updated.')
      }
      setSecret(resp.data)
      setGeminiModel(resp.data.model || geminiModel)
      setApiKeyInput('')
      setShowKey(false)
      setEditing(false)
      await loadData(scope)
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Could not save Gemini API key.')
    } finally {
      setSaving(false)
    }
  }

  const handleReactivate = async () => {
    setSaving(true)
    try {
      const { data } = await secretsApi.reactivateGemini()
      setSecret(data)
      toast.success('Key marked active again.')
      await loadData(scope)
    } catch {
      toast.error('Failed to reactivate key.')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!confirm('Remove your saved Gemini API key?')) return
    setSaving(true)
    try {
      await secretsApi.deleteGemini()
      setApiKeyInput('')
      setEditing(true)
      toast.success('Gemini API key removed.')
      await loadData(scope)
    } catch {
      toast.error('Failed to remove Gemini API key.')
    } finally {
      setSaving(false)
    }
  }

  // ── Groq key CRUD ───────────────────────────────────────────────────────

  const handleGroqModelChange = async (e: React.ChangeEvent<HTMLSelectElement>) => {
    const model = e.target.value
    setGroqModel(model)
    setGroqSaving(true)
    try {
      await secretsApi.updateGroq({ model })
      toast.success('Groq model updated')
      await loadGroq()
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Failed to update Groq model.')
    } finally {
      setGroqSaving(false)
    }
  }

  const handleSaveGroqKey = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmedKey = groqApiKeyInput.trim()

    if (!groqSecret?.has_key && trimmedKey.length < 10) {
      toast.error('Enter a valid Groq API key (at least 10 characters).')
      return
    }
    if (trimmedKey && trimmedKey.length < 10) {
      toast.error('New Groq API key must be at least 10 characters.')
      return
    }

    setGroqSaving(true)
    try {
      let resp
      if (trimmedKey) {
        resp = await secretsApi.saveGroq({
          api_key: trimmedKey,
          label: groqLabelInput.trim() || 'Primary Groq Key',
          model: groqModel || undefined,
        })
        toast.success(
          groqSecret?.has_key
            ? 'New Groq API key saved! Ready to run again.'
            : 'Groq API key saved and active for the PDF parser agent.'
        )
      } else {
        resp = await secretsApi.updateGroq({
          label: groqLabelInput.trim() || 'Primary Groq Key',
          model: groqModel || undefined,
        })
        toast.success('Groq key settings updated.')
      }
      setGroqSecret(resp.data)
      setGroqModel(resp.data.model || groqModel)
      setGroqApiKeyInput('')
      setGroqShowKey(false)
      setGroqEditing(false)
      await loadGroq()
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
      toast.error(detail || 'Could not save Groq API key.')
    } finally {
      setGroqSaving(false)
    }
  }

  const handleDeleteGroq = async () => {
    if (!confirm('Remove your saved Groq API key?')) return
    setGroqSaving(true)
    try {
      await secretsApi.deleteGroq()
      setGroqApiKeyInput('')
      setGroqEditing(true)
      toast.success('Groq API key removed.')
      await loadGroq()
    } catch {
      toast.error('Failed to remove Groq API key.')
    } finally {
      setGroqSaving(false)
    }
  }

  if (loading) {
    return (
      <div className="app-page flex items-center justify-center">
        <Loader2 className="w-7 h-7 animate-spin text-zinc-500" />
      </div>
    )
  }

  const isBlocked = secret?.status === 'blocked'
  const groqIsBlocked = groqSecret?.status === 'blocked'

  return (
    <main className="app-page app-shell">
      <div className="app-frame">
      <div className="max-w-5xl mx-auto space-y-5">
        <div className="mb-6 pb-5 border-b border-[var(--gf-line)] flex flex-wrap items-end justify-between gap-4">
          <div>
            <span className="dashboard-kicker text-[var(--gf-accent)]">API KEYS</span>
            <h1 className="page-pixel-title text-2xl sm:text-3xl mt-1.5">
              API <span className="page-pixel-highlight">Secrets</span>
            </h1>
            <p className="text-sm text-[var(--gf-text)] mt-1.5">
              Bring your own Gemini and Groq API keys. Swap keys anytime if you hit rate limits.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            {secret?.model && (
              <span className="badge bg-[var(--gf-surface)] text-[var(--gf-ink)] border border-[var(--gf-line)] px-3 py-1 font-mono text-[11px]">
                Gemini: {secret.model}
              </span>
            )}
            {groqSecret?.model && (
              <span className="badge bg-[var(--gf-surface)] text-[var(--gf-ink)] border border-[var(--gf-line)] px-3 py-1 font-mono text-[11px]">
                Groq: {groqSecret.model}
              </span>
            )}
          </div>
        </div>

        {/* Blocked / Free Tier Over Alert (Gemini) */}
        {isBlocked && (
          <div className="card p-4 mb-5 border-red-500/40 bg-red-500/10 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-red-400 flex-shrink-0 mt-0.5" />
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Current Gemini API key is blocked / free-tier quota over
                </h2>
                <p className="text-xs text-red-300 mt-0.5">
                  {secret?.block_reason || 'Quota exhausted or API key rejected.'}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setEditing(true)}
                className="btn-primary text-xs py-2 px-3"
              >
                <Pencil className="w-3.5 h-3.5" />
                Replace API Key
              </button>
              <button
                type="button"
                onClick={handleReactivate}
                disabled={saving}
                className="btn-secondary text-xs py-2 px-3"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Retry Existing Key
              </button>
            </div>
          </div>
        )}

        {/* Blocked alert (Groq) */}
        {groqIsBlocked && groqSecret?.has_key && (
          <div className="card p-4 mb-5 border-red-500/40 bg-red-500/10 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-red-400 flex-shrink-0 mt-0.5" />
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Current Groq API key is blocked
                </h2>
                <p className="text-xs text-red-300 mt-0.5">
                  {groqSecret.block_reason || 'Groq API key rejected.'}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setGroqEditing(true)}
                className="btn-primary text-xs py-2 px-3"
              >
                <Pencil className="w-3.5 h-3.5" />
                Replace API Key
              </button>
            </div>
          </div>
        )}

        {/* Gemini API Key Management Card */}
        <section className="card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-lg bg-[var(--gf-paper)] border border-[var(--gf-line)] flex items-center justify-center">
                <KeyRound className="w-4 h-4 text-[var(--gf-brand)]" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-[var(--gf-brand)]">Gemini API Key</h2>
                <p className="text-xs text-[var(--gf-text)]">
                  Encrypted at rest. Powers tailoring, ATS checks, and parsing.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <label className="label text-xs mb-0">Model</label>
              <select
                id="gemini-model-select"
                value={geminiModel || (secret?.model || GEMINI_MODELS[0])}
                onChange={handleGeminiModelChange}
                disabled={saving}
                className="input font-mono text-xs w-auto min-w-[170px]"
              >
                {GEMINI_MODELS.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>

              {secret?.has_key && !editing && (
                <>
                  <button
                    id="edit-gemini-key-btn"
                    type="button"
                    onClick={() => setEditing(true)}
                    className="btn-secondary text-xs py-2 px-3 whitespace-nowrap shrink-0"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Replace Key
                  </button>
                  <button
                    id="delete-gemini-key-btn"
                    type="button"
                    onClick={handleDelete}
                    disabled={saving}
                    className="btn-ghost text-xs py-2 px-3 text-red-500 hover:text-red-400 whitespace-nowrap shrink-0"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Remove
                  </button>
                </>
              )}
            </div>
          </div>

          {/* Saved Key Summary */}
          {secret?.has_key && !editing && (
            <div className="p-4 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)] flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-[var(--gf-brand)]">{secret.label}</span>
                  {secret.status === 'active' ? (
                    <span className="badge badge-score-high">
                      <CheckCircle2 className="w-3 h-3" /> Active
                    </span>
                  ) : (
                    <span className="badge badge-score-low">Blocked / Over</span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 text-xs font-mono text-[var(--gf-muted)]">
                  <span>Key: {secret.masked_key}</span>
                  <span>ID: {secret.key_fingerprint}</span>
                  <span>Free limit: {secret.free_tier_token_limit.toLocaleString()} tokens</span>
                </div>
              </div>
              <div className="flex items-center gap-2 text-xs text-emerald-500">
                <ShieldCheck className="w-4 h-4" />
                <span>Encrypted at rest</span>
              </div>
            </div>
          )}

          {/* Add / Edit Key Form */}
          {(!secret?.has_key || editing) && (
            <form onSubmit={handleSaveKey} className="space-y-4 pt-3 border-t border-[var(--gf-line)]">
              <div>
                <label htmlFor="gemini-api-key-input" className="label">
                  {secret?.has_key ? 'New Gemini API Key (leave blank to keep existing key)' : 'Gemini API Key'}
                </label>
                <div className="relative">
                  <input
                    id="gemini-api-key-input"
                    type={showKey ? 'text' : 'password'}
                    className="input pr-10 font-mono"
                    placeholder={secret?.has_key ? `Current: ${secret.masked_key} — paste new key to rotate` : 'AIzaSy...'}
                    value={apiKeyInput}
                    onChange={(e) => setApiKeyInput(e.target.value)}
                    autoComplete="off"
                    required={!secret?.has_key}
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((s) => !s)}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-white p-1"
                    aria-label={showKey ? 'Hide API key' : 'Show API key'}
                  >
                    {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label htmlFor="gemini-key-label-input" className="label">Key Label</label>
                  <input
                    id="gemini-key-label-input"
                    type="text"
                    className="input"
                    placeholder="e.g. Free Tier Key #1"
                    value={labelInput}
                    onChange={(e) => setLabelInput(e.target.value)}
                    maxLength={60}
                  />
                </div>
                <div>
                  <label htmlFor="gemini-token-limit-input" className="label">
                    Free-Tier Token Budget (chart threshold)
                  </label>
                  <input
                    id="gemini-token-limit-input"
                    type="number"
                    className="input font-mono"
                    min={100}
                    max={100000000}
                    value={limitInput}
                    onChange={(e) => setLimitInput(e.target.value)}
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  id="save-gemini-key-btn"
                  type="submit"
                  disabled={saving}
                  className="btn-primary text-xs"
                >
                  {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  {secret?.has_key ? 'Save Changes & Start Again' : 'Save Gemini API Key'}
                </button>
                {secret?.has_key && (
                  <button
                    type="button"
                    onClick={() => {
                      setEditing(false)
                      setApiKeyInput('')
                      setShowKey(false)
                    }}
                    className="btn-ghost text-xs"
                  >
                    Cancel
                  </button>
                )}
                {!secret?.has_key && secret?.server_fallback_available && (
                  <span className="text-xs text-zinc-500 ml-2">
                    Server fallback key is present, or add your own key above to override it.
                  </span>
                )}
              </div>
            </form>
          )}
        </section>

        {/* Groq API Key Management Card */}
        <section className="card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-lg bg-[var(--gf-paper)] border border-[var(--gf-line)] flex items-center justify-center">
                <KeyRound className="w-4 h-4 text-[var(--gf-brand)]" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-[var(--gf-brand)]">Groq API Key</h2>
                <p className="text-xs text-[var(--gf-text)]">
                  Encrypted at rest. Powers fast PDF parsing.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <label className="label text-xs mb-0">Model</label>
              <select
                id="groq-model-select"
                value={groqModel || (groqSecret?.model || GROQ_MODELS[0])}
                onChange={handleGroqModelChange}
                disabled={groqSaving}
                className="input font-mono text-xs w-auto min-w-[170px]"
              >
                {GROQ_MODELS.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>

              {groqSecret?.has_key && !groqEditing && (
                <>
                  <button
                    id="edit-groq-key-btn"
                    type="button"
                    onClick={() => setGroqEditing(true)}
                    className="btn-secondary text-xs py-2 px-3 whitespace-nowrap shrink-0"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Replace Key
                  </button>
                  <button
                    id="delete-groq-key-btn"
                    type="button"
                    onClick={handleDeleteGroq}
                    disabled={groqSaving}
                    className="btn-ghost text-xs py-2 px-3 text-red-500 hover:text-red-400 whitespace-nowrap shrink-0"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Remove
                  </button>
                </>
              )}
            </div>
          </div>

          {/* Saved Key Summary */}
          {groqSecret?.has_key && !groqEditing && (
            <div className="p-4 rounded-lg border border-[var(--gf-line)] bg-[var(--gf-paper)] flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-[var(--gf-brand)]">{groqSecret.label}</span>
                  {groqSecret.status === 'active' ? (
                    <span className="badge badge-score-high">
                      <CheckCircle2 className="w-3 h-3" /> Active
                    </span>
                  ) : (
                    <span className="badge badge-score-low">Blocked / Over</span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 text-xs font-mono text-[var(--gf-muted)]">
                  <span>Key: {groqSecret.masked_key}</span>
                  <span>ID: {groqSecret.key_fingerprint}</span>
                </div>
              </div>
              <div className="flex items-center gap-2 text-xs text-emerald-500">
                <ShieldCheck className="w-4 h-4" />
                <span>Encrypted at rest</span>
              </div>
            </div>
          )}

          {/* Add / Edit Key Form */}
          {(!groqSecret?.has_key || groqEditing) && (
            <form onSubmit={handleSaveGroqKey} className="space-y-4 pt-3 border-t border-[var(--gf-line)]">
              <div>
                <label htmlFor="groq-api-key-input" className="label">
                  {groqSecret?.has_key
                    ? 'New Groq API Key (leave blank to keep existing key)'
                    : 'Groq API Key'}
                </label>
                <div className="relative">
                  <input
                    id="groq-api-key-input"
                    type={groqShowKey ? 'text' : 'password'}
                    className="input pr-10 font-mono"
                    placeholder={
                      groqSecret?.has_key
                        ? `Current: ${groqSecret.masked_key} — paste new key to rotate`
                        : 'gsk_...'
                    }
                    value={groqApiKeyInput}
                    onChange={(e) => setGroqApiKeyInput(e.target.value)}
                    autoComplete="off"
                    required={!groqSecret?.has_key}
                  />
                  <button
                    type="button"
                    onClick={() => setGroqShowKey((s) => !s)}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-white p-1"
                    aria-label={groqShowKey ? 'Hide API key' : 'Show API key'}
                  >
                    {groqShowKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label htmlFor="groq-key-label-input" className="label">Key Label</label>
                  <input
                    id="groq-key-label-input"
                    type="text"
                    className="input"
                    placeholder="e.g. Free Tier Key #1"
                    value={groqLabelInput}
                    onChange={(e) => setGroqLabelInput(e.target.value)}
                    maxLength={60}
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  id="save-groq-key-btn"
                  type="submit"
                  disabled={groqSaving}
                  className="btn-primary text-xs"
                >
                  {groqSaving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  {groqSecret?.has_key ? 'Save Changes & Start Again' : 'Save Groq API Key'}
                </button>
                {groqSecret?.has_key && (
                  <button
                    type="button"
                    onClick={() => {
                      setGroqEditing(false)
                      setGroqApiKeyInput('')
                      setGroqShowKey(false)
                    }}
                    className="btn-ghost text-xs"
                  >
                    Cancel
                  </button>
                )}
              </div>
            </form>
          )}
        </section>

        {/* Observability Charts */}
        <ObservabilityCharts
          data={observability}
          scope={scope}
          onScopeChange={setScope}
          onRefresh={() => void loadData(scope)}
          loading={obsLoading}
        />
      </div>
      </div>
    </main>
  )
}
