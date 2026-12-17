import { Link, useLocation, useNavigate } from 'react-router-dom'
import {
  FilePlus2,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Moon,
  Sparkles,
  Sun,
  UserRound,
} from 'lucide-react'
import toast from 'react-hot-toast'
import PixelDocumentMark from '@/components/landing/PixelDocumentMark'
import { useAuthStore } from '@/store/useAuthStore'
import { useAppTheme } from '@/utils/theme'

export default function Navbar() {
  const { user, logout } = useAuthStore()
  const navigate = useNavigate()
  const location = useLocation()
  const { isDark, toggleTheme } = useAppTheme()

  const handleLogout = () => {
    logout()
    toast.success('Logged out')
    navigate('/login')
  }

  const navLinkClass = (path: string) => {
    const active = location.pathname === path || location.pathname.startsWith(`${path}/`)
    return `inline-flex items-center gap-1.5 px-2.5 h-full text-xs font-medium border-b-2 transition-colors ${
      active
        ? 'border-[var(--gf-accent)] text-[var(--gf-brand)]'
        : 'border-transparent text-[var(--gf-text)] hover:text-[var(--gf-brand)]'
    }`
  }

  return (
    <nav className="app-navbar sticky top-0 z-50 border-b glass">
      <div className="max-w-[74rem] mx-auto px-4 sm:px-8 h-16 flex items-center justify-between gap-4">
        {/* Brand */}
        <Link to="/dashboard" className="flex items-center gap-2.5 group">
          <div className="w-8 h-8 rounded-lg flex items-center justify-center text-[var(--gf-brand)] group-hover:scale-105 transition-transform">
            <PixelDocumentMark className="w-5 h-5" />
          </div>
          <span className="font-mono font-semibold text-sm tracking-tight text-[var(--gf-brand)]">
            buildCV
          </span>
          <span className="app-navbar-tag font-mono text-[10px] px-1.5 py-0.5 rounded hidden sm:inline">
            LAB
          </span>
        </Link>

        {/* Center/Right Nav */}
        <div className="flex items-center gap-1 sm:gap-2 h-full">
          <Link to="/dashboard" className={`${navLinkClass('/dashboard')} hidden sm:inline-flex`}>
            <LayoutDashboard className="w-3.5 h-3.5" />
            Dashboard
          </Link>
          <Link to="/jd-resume" className={`${navLinkClass('/jd-resume')} hidden md:inline-flex`}>
            <Sparkles className="w-3.5 h-3.5" />
            JD Resume
          </Link>
          <Link to="/templates" className={`${navLinkClass('/templates')} hidden sm:inline-flex`}>
            <FilePlus2 className="w-3.5 h-3.5" />
            Your Templates
          </Link>
          <Link to="/profile" className={navLinkClass('/profile')}>
            <UserRound className="w-3.5 h-3.5" />
            Profile
          </Link>
          <Link to="/secrets" className={navLinkClass('/secrets')}>
            <KeyRound className="w-3.5 h-3.5" />
            Secrets
          </Link>

          {/* Theme toggle */}
          <button
            id="theme-toggle"
            onClick={toggleTheme}
            className="btn-ghost w-9 h-9 p-0 justify-center ml-1"
            aria-label={`Switch to ${isDark ? 'light' : 'dark'} mode`}
            title={`Switch to ${isDark ? 'light' : 'dark'} mode`}
          >
            {isDark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>

          {/* User info */}
          {user && (
            <div className="app-navbar-user flex items-center gap-2 ml-1 pl-3">
              <div className="app-navbar-avatar w-7 h-7 rounded-md flex items-center justify-center">
                <span className="font-mono font-bold text-xs">
                  {user.username[0].toUpperCase()}
                </span>
              </div>
              <span className="app-navbar-muted text-xs font-mono hidden sm:block">
                {user.username}
              </span>
              <button
                id="logout-btn"
                onClick={handleLogout}
                className="btn-ghost w-8 h-8 p-0 justify-center hover:text-red-500"
                aria-label="Logout"
                title="Logout"
              >
                <LogOut className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>
      </div>
    </nav>
  )
}
