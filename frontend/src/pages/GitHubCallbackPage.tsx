import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { AlertCircle, Github, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { authApi, extractApiErrorMessage, githubOAuthApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

export const GITHUB_OAUTH_INTENT_KEY = 'github_oauth_intent'

export default function GitHubCallbackPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { token, setTokens, setUser } = useAuthStore()
  const handledRef = useRef(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [returnTo, setReturnTo] = useState<'/login' | '/profile'>('/login')

  useEffect(() => {
    if (handledRef.current) return
    handledRef.current = true

    const state = searchParams.get('state') || ''
    const code = searchParams.get('code') || undefined
    const oauthError = searchParams.get('error') || undefined
    const oauthErrorDesc = searchParams.get('error_description') || undefined

    const storedIntent = window.sessionStorage.getItem(GITHUB_OAUTH_INTENT_KEY)
    window.sessionStorage.removeItem(GITHUB_OAUTH_INTENT_KEY)

    const isConnectFlow =
      storedIntent === 'connect_repos' || (Boolean(token) && storedIntent !== 'login')
    setReturnTo(isConnectFlow ? '/profile' : '/login')

    if (!state) {
      setErrorMessage('Missing OAuth state parameter. Please restart GitHub authorization.')
      return
    }

    const complete = async () => {
      try {
        if (isConnectFlow) {
          if (!token) {
            setErrorMessage('You must be signed in to connect GitHub repositories.')
            return
          }
          const { data } = await githubOAuthApi.callback({
            code,
            state,
            error: oauthError,
            error_description: oauthErrorDesc,
          })
          if (data.status === 'insufficient_scope') {
            toast.error(
              data.status_reason ||
                'GitHub connected without private repository permissions. Re-authorize to include private repos.'
            )
          } else {
            toast.success(`Connected GitHub as @${data.github_login}`)
          }
          navigate('/profile', { replace: true })
          return
        }

        const { data } = await authApi.githubCallback({
          code,
          state,
          error: oauthError,
          error_description: oauthErrorDesc,
        })
        setTokens(data.access_token, data.refresh_token)
        const me = await authApi.me()
        setUser(me.data)
        toast.success(`Signed in with GitHub (@${data.github_login || me.data.username})`)
        navigate(data.next_path || '/dashboard', { replace: true })
      } catch (err: unknown) {
        setErrorMessage(
          extractApiErrorMessage(err, 'Could not complete GitHub authorization.')
        )
      }
    }

    void complete()
  }, [navigate, searchParams, setTokens, setUser, token])

  return (
    <div className="min-h-screen bg-[var(--gf-paper)] text-[var(--gf-ink)] flex items-center justify-center px-4">
      <div className="card p-6 w-full max-w-md text-center space-y-4">
        <div className="w-11 h-11 rounded-lg bg-[var(--gf-surface-soft)] border border-[var(--gf-line)] flex items-center justify-center mx-auto">
          {errorMessage ? (
            <AlertCircle className="w-5 h-5 text-red-500" />
          ) : (
            <Loader2 className="w-5 h-5 text-[var(--gf-accent)] animate-spin" />
          )}
        </div>

        {errorMessage ? (
          <>
            <h1 className="text-lg font-bold text-[var(--gf-brand)]">GitHub authorization failed</h1>
            <p className="text-sm text-[var(--gf-text)] leading-relaxed">{errorMessage}</p>
            <div className="flex items-center justify-center gap-3 pt-2">
              <Link to={returnTo} className="btn-primary text-xs">
                <Github className="w-3.5 h-3.5" />
                {returnTo === '/profile' ? 'Back to Profile' : 'Back to Sign In'}
              </Link>
            </div>
          </>
        ) : (
          <>
            <h1 className="text-lg font-bold text-[var(--gf-brand)]">Completing GitHub authorization…</h1>
            <p className="text-xs text-[var(--gf-muted)]">
              Validating OAuth state and securing your session.
            </p>
          </>
        )}
      </div>
    </div>
  )
}
