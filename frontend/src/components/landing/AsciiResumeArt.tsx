import { useEffect, useRef, useState } from 'react'
import { Pause, Play } from 'lucide-react'

export type BackendStatus = 'checking' | 'online' | 'offline'

export const BACKEND_BASE_URL = 'https://resume-builder-z2un.onrender.com/'
export const BACKEND_HEALTH_URL = 'https://resume-builder-z2un.onrender.com/health'

interface Dot {
  sx: number
  sy: number
  tx: number
  ty: number
  size: number
  delay: number
}

interface AsciiResumeArtProps {
  backendStatus?: BackendStatus
}

export default function AsciiResumeArt({ backendStatus }: AsciiResumeArtProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [paused, setPaused] = useState(false)
  const pausedRef = useRef(false)
  const [remoteStatus, setRemoteStatus] = useState<BackendStatus>(backendStatus ?? 'checking')

  useEffect(() => {
    pausedRef.current = paused
  }, [paused])

  useEffect(() => {
    if (backendStatus === 'online') {
      setRemoteStatus('online')
      return
    }
    if (import.meta.env.MODE === 'test' && backendStatus !== undefined) {
      setRemoteStatus(backendStatus)
      return
    }

    let active = true
    let retryTimer: ReturnType<typeof setTimeout> | undefined

    const pingBackend = async () => {
      try {
        const res = await fetch(BACKEND_HEALTH_URL, { method: 'GET' })
        if (!active) return
        if (res.ok) {
          setRemoteStatus('online')
          return
        }
      } catch {
        // Render service may be waking up or unreachable
      }
      if (!active) return
      setRemoteStatus('offline')
      retryTimer = setTimeout(() => {
        if (!active) return
        setRemoteStatus('checking')
        void pingBackend()
      }, 15_000)
    }

    setRemoteStatus(backendStatus ?? 'checking')
    void pingBackend()

    return () => {
      active = false
      if (retryTimer) clearTimeout(retryTimer)
    }
  }, [backendStatus])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const SIZE = 360
    const dpr = window.devicePixelRatio || 1
    canvas.width = SIZE * dpr
    canvas.height = SIZE * dpr
    ctx.scale(dpr, dpr)

    // Tighter grid for the exact fine halftone/dot-matrix look
    const GRID = 5
    const COLS = Math.floor(SIZE / GRID)
    const ROWS = Math.floor(SIZE / GRID)
    const dots: Dot[] = []

    // Returns dot density (0 to 1) for a resume document silhouette
    const getResumeWeight = (gx: number, gy: number) => {
      // Page bounds centered in the 72x72 grid
      const left = 18
      const right = 54
      const top = 12
      const bottom = 60

      if (gx < left || gx > right || gy < top || gy > bottom) return 0

      // Thick crisp page outline (2px border feel)
      const isBorder =
        gx === left ||
        gx === right ||
        gy === top ||
        gy === bottom ||
        gx === left + 1 ||
        gx === right - 1 ||
        gy === top + 1 ||
        gy === bottom - 1
      if (isBorder) return 1.0

      // Top-left avatar box
      if (gx >= 22 && gx <= 29 && gy >= 16 && gy <= 23) {
        const avatarBorder = gx === 22 || gx === 29 || gy === 16 || gy === 23
        return avatarBorder ? 0.95 : 0.45
      }

      // Name & subtitle bars
      if (gy >= 17 && gy <= 18 && gx >= 32 && gx <= 49) return 0.95
      if (gy === 21 && gx >= 32 && gx <= 44) return 0.55

      // Divider line
      if (gy === 26 && gx >= 22 && gx <= 49) return 0.35

      // Experience block
      if (gy === 30 && gx >= 22 && gx <= 34) return 0.9 // Heading
      if (gy === 33 && gx >= 22 && gx <= 49) return 0.55
      if (gy === 35 && gx >= 22 && gx <= 46) return 0.55
      if (gy === 37 && gx >= 22 && gx <= 41) return 0.55

      // Projects / Skills block
      if (gy === 42 && gx >= 22 && gx <= 33) return 0.9 // Heading
      if (gy === 45 && gx >= 22 && gx <= 49) return 0.55
      if (gy === 47 && gx >= 22 && gx <= 45) return 0.55
      if (gy === 49 && gx >= 22 && gx <= 38) return 0.55

      // Bottom skill pills
      if (gy >= 53 && gy <= 55 && gx >= 22 && gx <= 30) return 0.7
      if (gy >= 53 && gy <= 55 && gx >= 33 && gx <= 41) return 0.7
      if (gy >= 53 && gy <= 55 && gx >= 44 && gx <= 49) return 0.7

      // Subtle paper grain
      return 0.14
    }

    for (let gy = 0; gy < ROWS; gy++) {
      for (let gx = 0; gx < COLS; gx++) {
        const weight = getResumeWeight(gx, gy)
        if (weight > 0) {
          const tx = gx * GRID + GRID / 2
          const ty = gy * GRID + GRID / 2
          const angle = Math.random() * Math.PI * 2
          const radius = 25 + Math.random() * 125

          dots.push({
            sx: SIZE / 2 + Math.cos(angle) * radius,
            sy: SIZE / 2 + Math.sin(angle) * radius,
            tx,
            ty,
            size: weight * 3.4,
            delay: (gy - 12) * 0.018,
          })
        }
      }
    }

    let animId = 0
    let t = 0
    const CYCLE = 6.0

    const easeInOutCubic = (x: number) =>
      x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2

    const render = () => {
      if (!pausedRef.current) {
        t = (t + 0.016) % CYCLE
      }

      ctx.clearRect(0, 0, SIZE, SIZE)

      // Soft light circle on white background
      ctx.save()
      ctx.beginPath()
      ctx.arc(SIZE / 2, SIZE / 2, SIZE / 2 - 4, 0, Math.PI * 2)
      ctx.fillStyle = '#fafafa'
      ctx.fill()
      ctx.strokeStyle = '#eeeeee'
      ctx.lineWidth = 1
      ctx.stroke()
      ctx.clip()

      const scanY = t >= 2.2 && t <= 3.6 ? 60 + ((t - 2.2) / 1.4) * 240 : -1

      for (let i = 0; i < dots.length; i++) {
        const d = dots[i]
        let progress = 0

        if (t < 2.2) {
          const local = Math.max(0, Math.min(1, (t - d.delay) / 1.0))
          progress = easeInOutCubic(local)
        } else if (t < 4.3) {
          progress = 1
        } else if (t < 5.4) {
          const local = Math.max(0, Math.min(1, (t - 4.3 - d.delay * 0.5) / 0.75))
          progress = 1 - easeInOutCubic(local)
        } else {
          progress = 0
        }

        const driftX = Math.sin(t * 2 + d.ty * 0.04) * 6 * (1 - progress)
        const driftY = Math.cos(t * 2 + d.tx * 0.04) * 6 * (1 - progress)

        const cx = d.sx + driftX + (d.tx - (d.sx + driftX)) * progress
        const cy = d.sy + driftY + (d.ty - (d.sy + driftY)) * progress

        let boost = 0
        if (scanY > 0) {
          const dist = Math.abs(cy - scanY)
          if (dist < 14) boost = (1 - dist / 14) * 1.1
        }

        const r = Math.max(0.55, (d.size + boost) * 0.5)
        ctx.fillStyle = '#141414'
        ctx.fillRect(cx - r, cy - r, r * 2, r * 2)
      }

      // Checkmark badge after scanline completes
      if (t >= 3.5 && t <= 4.4) {
        const alpha = Math.min(1, (t - 3.5) * 4) * Math.min(1, (4.4 - t) * 4)
        ctx.save()
        ctx.globalAlpha = alpha
        ctx.fillStyle = '#141414'
        ctx.beginPath()
        ctx.arc(266, 294, 15, 0, Math.PI * 2)
        ctx.fill()

        ctx.strokeStyle = '#ffffff'
        ctx.lineWidth = 2.5
        ctx.lineCap = 'round'
        ctx.lineJoin = 'round'
        ctx.beginPath()
        ctx.moveTo(260, 294)
        ctx.lineTo(264.5, 298.5)
        ctx.lineTo(273, 289)
        ctx.stroke()
        ctx.restore()
      }

      ctx.restore()
      animId = requestAnimationFrame(render)
    }

    animId = requestAnimationFrame(render)
    return () => cancelAnimationFrame(animId)
  }, [])

  const effectiveStatus: BackendStatus =
    backendStatus === 'online' ? 'online' : remoteStatus

  const dotClass =
    effectiveStatus === 'online'
      ? 'bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.75)]'
      : effectiveStatus === 'checking'
        ? 'bg-amber-400 animate-pulse'
        : 'bg-red-500'

  const statusTitle =
    effectiveStatus === 'online'
      ? `Backend online (${BACKEND_BASE_URL})`
      : effectiveStatus === 'checking'
        ? `Checking backend (${BACKEND_BASE_URL})…`
        : `Backend offline (${BACKEND_BASE_URL})`

  const statusLabel =
    effectiveStatus === 'online'
      ? 'live'
      : effectiveStatus === 'checking'
        ? 'waking'
        : 'offline'

  return (
    <div className="landing-ascii-stage" aria-label="Interactive halftone resume illustration">
      <div className="w-full flex items-center justify-between text-[11px] font-mono text-[var(--landing-muted)] pb-2 border-b border-[var(--landing-line-soft)]">
        <span>resume.canvas</span>
        <span
          className="inline-flex items-center gap-1.5"
          title={statusTitle}
          data-backend-status={effectiveStatus}
          data-backend-url={BACKEND_BASE_URL}
        >
          <span
            data-testid="backend-live-dot"
            className={`w-2 h-2 rounded-full ${dotClass}`}
          />
          {statusLabel}
        </span>
      </div>

      <div className="my-3 flex items-center justify-center w-full select-none">
        <canvas
          ref={canvasRef}
          aria-label="Halftone resume silhouette animation"
          className="w-[300px] h-[300px] sm:w-[340px] sm:h-[340px] rounded-full"
        />
      </div>

      <div className="w-full flex items-center justify-between pt-2 border-t border-[var(--landing-line-soft)]">
        <span className="font-mono text-[10px] text-[var(--landing-muted)]">
          halftone · canvas · zero-overflow
        </span>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setPaused((prev) => !prev)}
            aria-label={paused ? 'Play animation' : 'Pause animation'}
            title={paused ? 'Play animation' : 'Pause animation'}
            className="inline-flex items-center justify-center w-7 h-7 rounded-md border border-[var(--landing-line)] bg-[var(--landing-surface)] text-[var(--landing-ink)] hover:bg-[var(--landing-hover)] transition-colors"
          >
            {paused ? <Play className="w-3 h-3" /> : <Pause className="w-3 h-3" />}
          </button>
        </div>
      </div>
    </div>
  )
}
