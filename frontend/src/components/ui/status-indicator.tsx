import { cn } from '@/lib/utils'
import type { DatabaseStatus, DeploymentStatus, ProjectStatus, ServiceHealth } from '@/types/domain'

type AnyStatus = ProjectStatus | ServiceHealth | DeploymentStatus | DatabaseStatus

const statusConfig: Record<AnyStatus, { label: string; dot: string; text: string }> = {
  running: { label: 'Running', dot: 'bg-status-healthy', text: 'text-status-healthy' },
  healthy: { label: 'Healthy', dot: 'bg-status-healthy', text: 'text-status-healthy' },
  succeeded: { label: 'Succeeded', dot: 'bg-status-healthy', text: 'text-status-healthy' },
  active: { label: 'Active', dot: 'bg-status-healthy', text: 'text-status-healthy' },
  deploying: { label: 'Deploying', dot: 'bg-status-info animate-pulse', text: 'text-status-info' },
  building: { label: 'Building', dot: 'bg-status-info animate-pulse', text: 'text-status-info' },
  recovering: { label: 'Recovering', dot: 'bg-status-info animate-pulse', text: 'text-status-info' },
  degraded: { label: 'Degraded', dot: 'bg-status-warning', text: 'text-status-warning' },
  detached: { label: 'Detached', dot: 'bg-status-warning', text: 'text-status-warning' },
  maintenance: { label: 'Maintenance', dot: 'bg-status-warning', text: 'text-status-warning' },
  rolled_back: { label: 'Rolled back', dot: 'bg-status-warning', text: 'text-status-warning' },
  error: { label: 'Error', dot: 'bg-status-danger', text: 'text-status-danger' },
  failed: { label: 'Failed', dot: 'bg-status-danger', text: 'text-status-danger' },
  down: { label: 'Down', dot: 'bg-status-danger', text: 'text-status-danger' },
  stopped: { label: 'Stopped', dot: 'bg-status-neutral', text: 'text-muted-foreground' },
  deleted: { label: 'Deleted', dot: 'bg-status-neutral', text: 'text-muted-foreground' },
}

export function StatusIndicator({
  status,
  showLabel = true,
  className,
}: {
  status: AnyStatus
  showLabel?: boolean
  className?: string
}) {
  const cfg = statusConfig[status]
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap', cfg.text, className)}>
      <span className={cn('h-2 w-2 rounded-full shrink-0', cfg.dot)} aria-hidden="true" />
      {showLabel && <span>{cfg.label}</span>}
    </span>
  )
}
