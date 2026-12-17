import React, { useEffect, useLayoutEffect, useState } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useLocation, useMatch } from 'react-router-dom'
import { Toaster } from 'react-hot-toast'
import { healthApi } from '@/api/client'
import { useAuthStore } from '@/store/useAuthStore'
import { applyDocumentTheme, readStoredDarkTheme } from '@/utils/theme'
import Landing from '@/pages/Landing'
import Login from '@/pages/Login'
import Register from '@/pages/Register'
import Dashboard from '@/pages/Dashboard'
import Editor from '@/pages/Editor'
import JDResumePage from '@/pages/JDResumePage'
import YourTemplatesPage from '@/pages/YourTemplatesPage'
import UploadResumePage from '@/pages/UploadResumePage'
import Profile from '@/pages/Profile'
import Secrets from '@/pages/Secrets'
import GitHubCallbackPage from '@/pages/GitHubCallbackPage'
import GoogleCallbackPage from '@/pages/GoogleCallbackPage'
import Navbar from '@/components/Navbar'
import ResumeChatbotDrawer from '@/components/copilot/ResumeChatbotDrawer'

export type BackendStatus = 'checking' | 'online' | 'offline'

function PrivateRoute({ children }: { children: React.ReactNode }) {
  const token = useAuthStore((s) => s.token)
  return token ? <>{children}</> : <Navigate to="/login" replace />
}

function PublicRoute({ children }: { children: React.ReactNode }) {
  const token = useAuthStore((s) => s.token)
  return token ? <Navigate to="/dashboard" replace /> : <>{children}</>
}

function AppRoutes() {
  const location = useLocation()
  const token = useAuthStore((s) => s.token)
  const editorMatch = useMatch('/editor/:id')
  const [backendStatus, setBackendStatus] = useState<BackendStatus>('checking')

  useLayoutEffect(() => {
    applyDocumentTheme(readStoredDarkTheme())
  }, [location.pathname])

  // Visiting the landing or sign-in page sends a lightweight health request to
  // Render. On a sleeping instance, the request itself triggers startup; retry
  // periodically until the service responds. No login credentials are involved.
  useEffect(() => {
    if (location.pathname !== '/' && location.pathname !== '/login') return

    let active = true
    let retryTimer: ReturnType<typeof setTimeout>

    const checkBackend = async () => {
      try {
        await healthApi.check()
        if (!active) return
        setBackendStatus('online')
        return
      } catch {
        // Render may need time to start a sleeping service.
      }

      if (!active) return
      setBackendStatus('offline')
      retryTimer = setTimeout(() => {
        if (!active) return
        setBackendStatus('checking')
        void checkBackend()
      }, 15_000)
    }

    setBackendStatus('checking')
    void checkBackend()

    return () => {
      active = false
      clearTimeout(retryTimer)
    }
  }, [location.pathname])

  return (
    <>
      <Toaster
        position="top-right"
        toastOptions={{
          style: {
            background: '#121215',
            color: '#fff',
            border: '1px solid #27272A',
            fontFamily: 'Inter, sans-serif',
            fontSize: '0.875rem',
          },
        }}
      />
      <Routes>
        {/* Public */}
        <Route path="/" element={<Landing backendStatus={backendStatus} />} />
        <Route path="/login"    element={<PublicRoute><Login backendStatus={backendStatus} /></PublicRoute>} />
        <Route path="/register" element={<PublicRoute><Register /></PublicRoute>} />
        <Route path="/auth/github/callback" element={<GitHubCallbackPage />} />
        <Route path="/auth/google/callback" element={<GoogleCallbackPage />} />

        {/* Protected */}
        <Route path="/dashboard"       element={<PrivateRoute><><Navbar /><Dashboard /></></PrivateRoute>} />
        <Route path="/editor/:id"      element={<PrivateRoute><><Navbar /><Editor /></></PrivateRoute>} />
        <Route path="/editor/new"      element={<PrivateRoute><><Navbar /><Editor /></></PrivateRoute>} />
        <Route path="/jd-resume"       element={<PrivateRoute><><Navbar /><JDResumePage /></></PrivateRoute>} />
        <Route path="/templates"       element={<PrivateRoute><><Navbar /><YourTemplatesPage /></></PrivateRoute>} />
        <Route path="/upload-resume"   element={<PrivateRoute><><Navbar /><UploadResumePage /></></PrivateRoute>} />
        <Route path="/profile"         element={<PrivateRoute><><Navbar /><Profile /></></PrivateRoute>} />
        <Route path="/secrets"         element={<PrivateRoute><><Navbar /><Secrets /></></PrivateRoute>} />

        {/* Catch-all */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      {token &&
        location.pathname !== '/' &&
        location.pathname !== '/login' &&
        location.pathname !== '/register' &&
        !location.pathname.startsWith('/auth/') && (
          <ResumeChatbotDrawer resumeId={editorMatch?.params?.id ?? null} />
        )}
    </>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  )
}
