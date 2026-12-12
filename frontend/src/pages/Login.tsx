import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Eye, EyeOff, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { authApi } from '@/api/client'
import AuthShell from '@/components/auth/AuthShell'
import GitHubSignInButton from '@/components/auth/GitHubSignInButton'
import GoogleSignInButton from '@/components/auth/GoogleSignInButton'
import { useAuthStore } from '@/store/useAuthStore'

type BackendStatus = 'checking' | 'online' | 'offline'

export default function Login({ backendStatus }: { backendStatus: BackendStatus }) {
  const navigate = useNavigate()
  const { setTokens, setUser } = useAuthStore()
  const [form, setForm] = useState({ username: '', password: '' })
  const [show, setShow] = useState(false)
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.username || !form.password) return
    setLoading(true)
    try {
      const { data } = await authApi.login(form.username, form.password)
      setTokens(data.access_token, data.refresh_token)
      const me = await authApi.me()
      setUser(me.data)
      toast.success(`Welcome back, ${me.data.username}!`)
      navigate('/dashboard')
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Login failed. Check credentials.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <AuthShell
      title="Sign in"
      subtitle="Access your saved profile, resumes, and GitHub workspace."
      kicker="SIGN IN · WORKSPACE"
      backendStatus={backendStatus}
      footer={
        <>
          Don&apos;t have an account?{' '}
          <Link to="/register" className="text-[var(--gf-accent)] font-semibold hover:underline">
            Create one
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="card p-6 space-y-4">
        <div>
          <label htmlFor="username" className="label">Username</label>
          <input
            id="username"
            type="text"
            autoComplete="username"
            className="input"
            placeholder="yourname"
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
            required
          />
        </div>

        <div>
          <label htmlFor="password" className="label">Password</label>
          <div className="relative">
            <input
              id="password"
              type={show ? 'text' : 'password'}
              autoComplete="current-password"
              className="input pr-10"
              placeholder="••••••••"
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
              required
            />
            <button
              type="button"
              onClick={() => setShow(!show)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-[var(--gf-muted)] hover:text-[var(--gf-ink)]"
              tabIndex={-1}
              aria-label={show ? 'Hide password' : 'Show password'}
            >
              {show ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </div>
        </div>

        <button
          id="login-submit"
          type="submit"
          disabled={loading}
          className="btn-primary w-full justify-center py-2.5"
        >
          {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
          {loading ? 'Signing in…' : 'Sign In'}
        </button>

        <div className="relative py-1">
          <div className="absolute inset-0 flex items-center">
            <span className="w-full border-t border-[var(--gf-line)]" />
          </div>
          <div className="relative flex justify-center text-[10px] font-mono uppercase tracking-wider">
            <span className="bg-[var(--gf-surface)] px-2 text-[var(--gf-muted)]">or</span>
          </div>
        </div>

        <div className="space-y-3">
          <GoogleSignInButton />
          <GitHubSignInButton />
        </div>
      </form>
    </AuthShell>
  )
}
