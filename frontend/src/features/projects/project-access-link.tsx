import { ExternalLink, Globe } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { Project } from '@/types/domain'

export function projectAccessUrl(project: Project): string {
  const exposure = project.publicExposure
  if (project.visibility === 'public' && exposure?.publicUrl &&
      (!exposure.expiresAt || Date.parse(exposure.expiresAt) > Date.now())) {
    try {
      const url = new URL(exposure.publicUrl)
      if (url.protocol === 'https:' && !url.username && !url.password) return exposure.publicUrl
    } catch { /* Fall back to the registered private domain. */ }
  }
  return `https://${project.domain}`
}

export function ProjectAccessLink({ project, compact = false, icon = true, className }: {
  project: Project
  compact?: boolean
  icon?: boolean
  className?: string
}) {
  const url = projectAccessUrl(project)
  const isPublic = url === project.publicExposure?.publicUrl && project.visibility === 'public'
  return (
    <a href={url} target="_blank" rel="noopener noreferrer"
       title={`Open ${url} (${isPublic ? 'public share' : 'internal domain'})`}
       className={cn('inline-flex min-w-0 items-center gap-1.5 font-mono text-xs', className)}>
      {icon && <Globe className="h-3.5 w-3.5 shrink-0" />}
      <span className="truncate">{compact ? url.replace(/^https:\/\//, '') : url}</span>
      <ExternalLink className="h-3 w-3 shrink-0" />
    </a>
  )
}
