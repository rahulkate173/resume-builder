import { useResumeStore } from '@/store/useResumeStore'
import { User, Briefcase, GraduationCap, FolderOpen, Wrench, FileText, Trophy, BookmarkCheck } from 'lucide-react'
import clsx from 'clsx'
import PersonalSection from './sections/PersonalSection'
import ExperienceSection from './sections/ExperienceSection'
import EducationSection from './sections/EducationSection'
import ProjectsSection from './sections/ProjectsSection'
import SkillsSection from './sections/SkillsSection'
import AchievementsSection from './sections/AchievementsSection'
import FeaturedSection from './sections/FeaturedSection'
import JobDetailsSection from './sections/JobDetailsSection'

const TABS = [
  { key: 'job',          label: 'Job Details',  icon: FileText      },
  { key: 'personal',     label: 'Personal',     icon: User          },
  { key: 'experience',   label: 'Experience',   icon: Briefcase     },
  { key: 'education',    label: 'Education',    icon: GraduationCap },
  { key: 'projects',     label: 'Projects',     icon: FolderOpen    },
  { key: 'skills',       label: 'Skills',       icon: Wrench        },
  { key: 'achievements', label: 'Achievements', icon: Trophy        },
  { key: 'featured',     label: 'Featured',     icon: BookmarkCheck },
]

export default function FormEditor({ profileOnly = false }: { profileOnly?: boolean }) {
  const { activeTab, setActiveTab } = useResumeStore()
  const tabs = profileOnly ? TABS.filter(({ key }) => key !== 'job') : TABS

  const renderSection = () => {
    switch (activeTab) {
      case 'job':          return <JobDetailsSection />
      case 'personal':     return <PersonalSection />
      case 'experience':   return <ExperienceSection />
      case 'education':    return <EducationSection />
      case 'projects':     return <ProjectsSection />
      case 'skills':       return <SkillsSection />
      case 'achievements': return <AchievementsSection />
      case 'featured':     return <FeaturedSection />
      default:             return <PersonalSection />
    }
  }

  return (
    <div className={clsx('flex flex-col', !profileOnly && 'h-full')}>
      {/* Tabs */}
      <div className="flex overflow-x-auto border-b border-[var(--gf-line)] bg-[var(--gf-surface)] px-3 pt-2 gap-1 shrink-0">
        {tabs.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            id={`tab-${key}`}
            onClick={() => setActiveTab(key)}
            className={clsx(
              'flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-md whitespace-nowrap transition-all border-b-2 -mb-px',
              activeTab === key
                ? 'border-[var(--gf-accent)] text-[var(--gf-brand)] bg-[var(--gf-paper)]'
                : 'border-transparent text-[var(--gf-muted)] hover:text-[var(--gf-brand)] hover:bg-[var(--gf-hover)]'
            )}
          >
            <Icon className="w-3.5 h-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* Section content */}
      <div className={clsx('p-5 animate-fade-in', !profileOnly && 'flex-1 overflow-y-auto')}>
        {renderSection()}
      </div>
    </div>
  )
}
