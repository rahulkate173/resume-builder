import { useEffect, useState } from 'react'
import { Github, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { authApi, extractApiErrorMessage } from '@/api/client'
import { GITHUB_OAUTH_INTENT_KEY } from '@/pages/GitHubCallbackPage'

interface GitHubSignInButtonProps {
  nextPath?: string
  onRedirect?: (authorizeUrl: string) => void
}

export default function GitHubSignInButton({
  nextPath = '/dashboard',
  onRedirect,
}: GitHubSignInButtonProps) {
  const [oauthEnabled, setOauthEnabled] = useState<boolean | null>(null)
  const [loginExplanation, setLoginExplanation] = useState(
    'Uses read-only identity scopes (read:user, user:email) with no repository access.'
  )
  const [starting, setStarting] = useState(false)

  useEffect(() => {
    let active = true
    authApi
      .githubConfig()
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

  const handleGitHubSignIn = async () => {
    if (oauthEnabled === false) {
      toast.error('GitHub OAuth is not configured on the server yet.')
      return
    }
    setStarting(true)
    try {
      const redirectUri = `${window.location.origin}/auth/github/callback`
      const { data } = await authApi.githubStart(redirectUri, nextPath)
      window.sessionStorage.setItem(GITHUB_OAUTH_INTENT_KEY, 'login')
      if (onRedirect) {
        onRedirect(data.authorize_url)
      } else {
        window.location.assign(data.authorize_url)
      }
    } catch (err: unknown) {
      toast.error(
        extractApiErrorMessage(err, 'Could not start GitHub sign-in.')
      )
      setStarting(false)
    }
  }

  return (
    <div className="space-y-2">
      <button
        id="github-login-btn"
        type="button"
        onClick={handleGitHubSignIn}
        disabled={starting || oauthEnabled === false}
        className="btn-secondary w-full justify-center py-2.5 disabled:opacity-50"
      >
        {starting ? (
          <Loader2 className="w-4 h-4 animate-spin" />
        ) : (
          <Github className="w-4 h-4" />
        )}
        {starting ? 'Redirecting to GitHub…' : 'Continue with GitHub'}
      </button>
      <p className="text-[11px] text-zinc-500 text-center leading-relaxed">
        {oauthEnabled === false
          ? 'GitHub OAuth is disabled on this server (missing GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET).'
          : loginExplanation}
      </p>
    </div>
  )
}
