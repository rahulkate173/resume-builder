import { useResumeStore } from '@/store/useResumeStore'
import { Trash2 } from 'lucide-react'

export default function AchievementsSection() {
  const { resume, setField } = useResumeStore()

  return (
    <div className="space-y-5 animate-slide-up">
      <p className="section-heading">Achievements &amp; Awards</p>
      {resume.achievements.map((a, i) => (
        <div key={i} className="card p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-400">Achievement {i + 1}</span>
            <button
              type="button"
              aria-label={`Remove achievement ${i + 1}`}
              onClick={() => setField('achievements', resume.achievements.filter((_, idx) => idx !== i))}
              className="text-zinc-600 hover:text-red-400 transition-colors p-1"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
          <input
            className="input text-xs"
            placeholder="Title (e.g. Hackathon 1st Place, Oracle Certified Professional)"
            value={a.title}
            onChange={(e) => {
              const ach = [...resume.achievements]
              ach[i] = { ...ach[i], title: e.target.value }
              setField('achievements', ach)
            }}
          />
          <textarea
            className="textarea text-xs"
            rows={2}
            placeholder="Issuer, date, or brief impact description…"
            value={a.description}
            onChange={(e) => {
              const ach = [...resume.achievements]
              ach[i] = { ...ach[i], description: e.target.value }
              setField('achievements', ach)
            }}
          />
        </div>
      ))}
      <button
        type="button"
        onClick={() => setField('achievements', [...resume.achievements, { title: '', description: '' }])}
        className="btn-ghost text-xs w-full justify-center"
      >
        + Add Achievement
      </button>

      <div className="divider pt-1" />
      <p className="section-heading">Certifications &amp; Licenses</p>
      {resume.certifications.map((c, i) => (
        <div key={i} className="card p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-400">Certification {i + 1}</span>
            <button
              type="button"
              aria-label={`Remove certification ${i + 1}`}
              onClick={() => setField('certifications', resume.certifications.filter((_, idx) => idx !== i))}
              className="text-zinc-600 hover:text-red-400 transition-colors p-1"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <input
              className="input text-xs"
              placeholder="Cert name"
              value={c.name}
              onChange={(e) => {
                const certs = [...resume.certifications]
                certs[i] = { ...certs[i], name: e.target.value }
                setField('certifications', certs)
              }}
            />
            <input
              className="input text-xs"
              placeholder="Issuer"
              value={c.issuer}
              onChange={(e) => {
                const certs = [...resume.certifications]
                certs[i] = { ...certs[i], issuer: e.target.value }
                setField('certifications', certs)
              }}
            />
            <input
              className="input text-xs"
              placeholder="Date (e.g. 2025)"
              value={c.date || ''}
              onChange={(e) => {
                const certs = [...resume.certifications]
                certs[i] = { ...certs[i], date: e.target.value }
                setField('certifications', certs)
              }}
            />
            <input
              className="input text-xs"
              placeholder="Credential URL"
              value={c.link || ''}
              onChange={(e) => {
                const certs = [...resume.certifications]
                certs[i] = { ...certs[i], link: e.target.value }
                setField('certifications', certs)
              }}
            />
          </div>
        </div>
      ))}
      <button
        type="button"
        onClick={() => setField('certifications', [...resume.certifications, { name: '', issuer: '', date: '', link: '' }])}
        className="btn-ghost text-xs w-full justify-center"
      >
        + Add Certification
      </button>
    </div>
  )
}
