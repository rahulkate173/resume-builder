export default function PixelDocumentMark({ className = 'w-5 h-5' }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <rect x="4" y="2" width="12" height="4" fill="currentColor" />
      <rect x="3" y="6" width="14" height="2" fill="#2563eb" />
      <rect
        x="4"
        y="8"
        width="16"
        height="14"
        rx="1.5"
        fill="currentColor"
        fillOpacity="0.06"
        stroke="currentColor"
        strokeWidth="1.6"
      />
      <rect x="7" y="11" width="10" height="2" rx="0.5" fill="#2563eb" />
      <rect x="7" y="15" width="8" height="1.8" rx="0.5" fill="currentColor" fillOpacity="0.7" />
      <rect x="7" y="18.2" width="6" height="1.8" rx="0.5" fill="currentColor" fillOpacity="0.45" />
    </svg>
  )
}
