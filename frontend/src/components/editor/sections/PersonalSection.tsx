import { useResumeStore } from '@/store/useResumeStore'

export default function PersonalSection() {
  const { resume, setField } = useResumeStore()
  return (
    <div className="space-y-5 animate-slide-up">
      <p className="section-heading">Personal Information</p>
      <div className="grid grid-cols-2 gap-3">
        <div className="col-span-2 sm:col-span-1">
          <label className="label">Full Name *</label>
          <input id="full-name" className="input" placeholder="Jane Doe"
            value={resume.full_name} onChange={e => setField('full_name', e.target.value)} />
        </div>
        <div className="col-span-2 sm:col-span-1">
          <label className="label">Email *</label>
          <input id="email" className="input" type="email" placeholder="jane@example.com"
            value={resume.email} onChange={e => setField('email', e.target.value)} />
        </div>
        <div>
          <label className="label">Phone</label>
          <input id="phone" className="input" placeholder="+1-555-0100"
            value={resume.phone} onChange={e => setField('phone', e.target.value)} />
        </div>
        <div>
          <label className="label">Location</label>
          <input id="location" className="input" placeholder="San Francisco, CA"
            value={resume.location} onChange={e => setField('location', e.target.value)} />
        </div>
      </div>

      <div className="divider pt-1" />
      <p className="section-heading">Online Presence</p>
      <div className="grid grid-cols-2 gap-3">
        {([
          ['linkedin',   'LinkedIn URL',    'https://linkedin.com/in/…'],
          ['github',     'GitHub URL',      'https://github.com/…'],
          ['leetcode',   'LeetCode URL',    'https://leetcode.com/u/…'],
          ['codeforces', 'Codeforces URL',  'https://codeforces.com/profile/…'],
          ['portfolio',  'Portfolio',       'https://yoursite.com'],
          ['kaggle',     'Kaggle URL',      'https://kaggle.com/…'],
          ['twitter',    'Twitter / X URL', 'https://x.com/…'],
        ] as [keyof typeof resume, string, string][]).map(([field, label, ph]) => (
          <div key={field}>
            <label className="label">{label}</label>
            <input className="input" placeholder={ph}
              value={resume[field] as string}
              onChange={e => setField(field, e.target.value)} />
          </div>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="label">LinkedIn username</label>
          <input className="input" placeholder="jane-doe"
            value={resume.linkedin_username}
            onChange={e => setField('linkedin_username', e.target.value)} />
        </div>
        <div>
          <label className="label">GitHub username</label>
          <input className="input" placeholder="janedoe"
            value={resume.github_username}
            onChange={e => setField('github_username', e.target.value)} />
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <p className="label mb-0">Custom links</p>
          <button
            type="button"
            className="btn-ghost text-xs py-1 px-2"
            onClick={() => setField('custom_links', [...resume.custom_links, { label: '', url: '' }])}
          >
            + Add link
          </button>
        </div>
        {resume.custom_links.map((link, index) => (
          <div key={index} className="grid grid-cols-[1fr_2fr_auto] gap-2">
            <input className="input" aria-label={`Custom link ${index + 1} label`}
              placeholder="Label" value={link.label}
              onChange={e => setField('custom_links', resume.custom_links.map((item, i) =>
                i === index ? { ...item, label: e.target.value } : item))} />
            <input className="input" aria-label={`Custom link ${index + 1} URL`}
              placeholder="https://example.com" value={link.url}
              onChange={e => setField('custom_links', resume.custom_links.map((item, i) =>
                i === index ? { ...item, url: e.target.value } : item))} />
            <button type="button" className="btn-ghost text-xs text-zinc-500 hover:text-red-400"
              aria-label={`Remove custom link ${index + 1}`}
              onClick={() => setField('custom_links', resume.custom_links.filter((_, i) => i !== index))}>
              Remove
            </button>
          </div>
        ))}
      </div>

      <div className="divider pt-1" />
      <p className="section-heading">Professional Summary</p>
      <textarea className="textarea" rows={4}
        placeholder="3–4 sentences describing your professional identity, top strengths, and career goals…"
        value={resume.professional_summary}
        onChange={e => setField('professional_summary', e.target.value)} />
    </div>
  )
}
