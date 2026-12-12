import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { AlertCircle, ArrowLeft, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { authApi, extractApiErrorMessage } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'

export default function GoogleCallbackPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { setTokens, setUser } = useAuthStore()
  const handledRef = useRef(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  useEffect(() => {
    if (handledRef.current) return
    handledRef.current = true

    const state = searchParams.get('state') || ''
    const code = searchParams.get('code') || undefined
    const oauthError = searchParams.get('error') || undefined
    const oauthErrorDesc = searchParams.get('error_description') || undefined

    if (!state) {
      setErrorMessage('Missing OAuth state parameter. Please restart Google sign-in.')
      return
    }

    const complete = async () => {
      try {
        const { data } = await authApi.googleCallback({
          code,
          state,
          error: oauthError,
          error_description: oauthErrorDesc,
        })
        setTokens(data.access_token, data.refresh_token)
        const me = await authApi.me()
        setUser(me.data)
        if (data.is_new_user) {
          toast.success('Account created with Google! Welcome aboard 🎉')
        } else {
          toast.success(`Signed in with Google (${data.google_email || me.data.username})`)
        }
        navigate(data.next_path || '/dashboard', { replace: true })
      } catch (err: unknown) {
        setErrorMessage(
          extractApiErrorMessage(err, 'Could not complete Google sign-in.')
        )
      }
    }

    void complete()
  }, [navigate, searchParams, setTokens, setUser])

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
            <h1 className="text-lg font-bold text-[var(--gf-brand)]">Google sign-in failed</h1>
            <p className="text-sm text-[var(--gf-text)] leading-relaxed">{errorMessage}</p>
            <div className="flex items-center justify-center gap-3 pt-2">
              <Link to="/login" className="btn-primary text-xs">
                <ArrowLeft className="w-3.5 h-3.5" />
                Back to Sign In
              </Link>
            </div>
          </>
        ) : (
          <>
            <h1 className="text-lg font-bold text-[var(--gf-brand)]">Completing Google sign-in…</h1>
            <p className="text-xs text-[var(--gf-muted)]">
              Validating OAuth state and securing your session.
            </p>
          </>
        )}
      </div>
    </div>
  )
}
