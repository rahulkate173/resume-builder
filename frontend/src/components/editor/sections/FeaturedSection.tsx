import { useResumeStore } from '@/store/useResumeStore'
import { ExternalLink, Trash2 } from 'lucide-react'

export default function FeaturedSection() {
  const { resume, setField } = useResumeStore()

  return (
    <div className="space-y-5 animate-slide-up">
      <div>
        <p className="section-heading">Featured Posts &amp; Highlights</p>
        <p className="text-xs text-[var(--gf-muted)] mt-1">
          Showcase notable LinkedIn posts, case studies, or live links imported from your profile.
        </p>
      </div>

      {resume.featured_posts.map((post, i) => (
        <div key={i} className="card p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-400">Featured Item {i + 1}</span>
            <div className="flex items-center gap-1">
              {post.url && (
                <a
                  href={post.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-zinc-500 hover:text-[var(--gf-accent)] p-1"
                  aria-label={`Open featured item ${i + 1}`}
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                </a>
              )}
              <button
                type="button"
                aria-label={`Remove featured item ${i + 1}`}
                onClick={() => setField('featured_posts', resume.featured_posts.filter((_, idx) => idx !== i))}
                className="text-zinc-600 hover:text-red-400 transition-colors p-1"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <input
              className="input text-xs"
              placeholder="Title (e.g. WebWale — Case Study)"
              value={post.title}
              onChange={(e) => {
                const next = [...resume.featured_posts]
                next[i] = { ...next[i], title: e.target.value }
                setField('featured_posts', next)
              }}
            />
            <input
              className="input text-xs"
              placeholder="Subtitle / Domain (optional)"
              value={post.subtitle}
              onChange={(e) => {
                const next = [...resume.featured_posts]
                next[i] = { ...next[i], subtitle: e.target.value }
                setField('featured_posts', next)
              }}
            />
          </div>

          <input
            className="input text-xs"
            placeholder="https://www.linkedin.com/feed/update/..."
            value={post.url}
            onChange={(e) => {
              const next = [...resume.featured_posts]
              next[i] = { ...next[i], url: e.target.value }
              setField('featured_posts', next)
            }}
          />

          <textarea
            className="textarea text-xs"
            rows={2}
            placeholder="Brief takeaway or highlight…"
            value={post.description}
            onChange={(e) => {
              const next = [...resume.featured_posts]
              next[i] = { ...next[i], description: e.target.value }
              setField('featured_posts', next)
            }}
          />
        </div>
      ))}

      <button
        type="button"
        onClick={() =>
          setField('featured_posts', [
            ...resume.featured_posts,
            { title: '', subtitle: '', description: '', url: '' },
          ])
        }
        className="btn-ghost text-xs w-full justify-center"
      >
        + Add Featured Post
      </button>
    </div>
  )
}
