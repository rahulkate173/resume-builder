import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { authApi, extractApiErrorMessage } from '@/api/client'

interface GoogleSignInButtonProps {
  nextPath?: string
  onRedirect?: (authorizeUrl: string) => void
}

function GoogleLogo() {
  return (
    <svg className="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
      />
      <path
        fill="#FBBC05"
        d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
      />
    </svg>
  )
}

export default function GoogleSignInButton({
  nextPath = '/dashboard',
  onRedirect,
}: GoogleSignInButtonProps) {
  const [oauthEnabled, setOauthEnabled] = useState<boolean | null>(null)
  const [loginExplanation, setLoginExplanation] = useState(
    'Uses basic identity scopes (openid, email, profile) to verify your Google account.'
  )
  const [starting, setStarting] = useState(false)

  useEffect(() => {
    let active = true
    authApi
      .googleConfig()
      .then(({ data }) => {
        if (!active) return
        setOauthEnabled(Boolean(data.enabled))
        if (data.login_explanation) setLoginExplanation(data.login_explanation)
      })
      .catch(() => {
        // Leave null while backend wakes up or in unit tests without mock
      })
    return () => {
      active = false
    }
  }, [])

  const handleGoogleSignIn = async () => {
    if (oauthEnabled === false) {
      toast.error('Google OAuth is not configured on the server yet.')
      return
    }
    setStarting(true)
    try {
      const redirectUri = `${window.location.origin}/auth/google/callback`
      const { data } = await authApi.googleStart(redirectUri, nextPath)
      if (onRedirect) {
        onRedirect(data.authorize_url)
      } else {
        window.location.assign(data.authorize_url)
      }
    } catch (err: unknown) {
      toast.error(extractApiErrorMessage(err, 'Could not start Google sign-in.'))
      setStarting(false)
    }
  }

  return (
    <div className="space-y-1.5">
      <button
        id="google-login-btn"
        type="button"
        onClick={handleGoogleSignIn}
        disabled={starting || oauthEnabled === false}
        className="btn-secondary w-full justify-center py-2.5 disabled:opacity-50"
      >
        {starting ? <Loader2 className="w-4 h-4 animate-spin" /> : <GoogleLogo />}
        {starting ? 'Redirecting to Google…' : 'Continue with Google'}
      </button>
      <p className="text-[11px] text-zinc-500 text-center leading-relaxed">
        {oauthEnabled === false
          ? 'Google OAuth is disabled on this server (missing GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET).'
          : loginExplanation}
      </p>
    </div>
  )
}
