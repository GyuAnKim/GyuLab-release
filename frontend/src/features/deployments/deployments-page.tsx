import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, ChevronDown, ChevronUp, RotateCcw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { useCurrentUser, usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { canAccessProject } from '@/lib/permissions'
import { formatDuration, formatRelativeTime } from '@/lib/utils'
import type { Deployment, DeploymentStatus } from '@/types/domain'

export function DeploymentsPage() {
  const qc = useQueryClient()
  const user = useCurrentUser()
  const canManage = usePermission('deployments:manage')
  const { data: deployments = [], isLoading } = useQuery({
    queryKey: ['deployments'],
    queryFn: () => resourcesApi.listDeployments(),
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === 'building') ? 2000 : false),
  })

  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | DeploymentStatus>('all')
  const [targetFilter, setTargetFilter] = useState<string>('all')
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [rollbackTarget, setRollbackTarget] = useState<Deployment | null>(null)

  const rollbackMutation = useMutation({
    mutationFn: (target: Deployment) => resourcesApi.rollbackDeployment(target.id, target.projectName),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['deployments'] })
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      toast.success(res.message)
      setRollbackTarget(null)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return deployments
      .filter((d) => canAccessProject(user, d.projectName))
      .filter((d) => {
        if (statusFilter !== 'all' && d.status !== statusFilter) return false
        if (targetFilter !== 'all' && (d.targetType ?? 'gyulab_private') !== targetFilter) return false
        if (!q) return true
        return (
          d.projectName.toLowerCase().includes(q) ||
          d.version.toLowerCase().includes(q) ||
          d.commitMessage.toLowerCase().includes(q) ||
          d.commitSha.toLowerCase().includes(q) ||
          (d.profileName ?? '').toLowerCase().includes(q) ||
          (d.targetName ?? '').toLowerCase().includes(q)
        )
      })
  }, [deployments, user, query, statusFilter, targetFilter])

  const pagination = usePagination(filtered, 5)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Deployments"
        description="Deployment history, build logs, failed rollout diagnostics, and verified rollback controls."
      />

      <div className="flex flex-wrap items-center gap-2.5">
        <SearchInput
          value={query}
          onChange={(v) => {
            setQuery(v)
            pagination.setPage(1)
          }}
          placeholder="Search project, version, commit..."
        />
        <Select
          aria-label="Filter by status"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as 'all' | DeploymentStatus)
            pagination.setPage(1)
          }}
        >
          <option value="all">All statuses</option>
          <option value="succeeded">Succeeded</option>
          <option value="failed">Failed</option>
          <option value="rolled_back">Rolled back</option>
          <option value="building">Building</option>
        </Select>
        <Select
          aria-label="Filter by deployment target"
          value={targetFilter}
          onChange={(e) => {
            setTargetFilter(e.target.value)
            pagination.setPage(1)
          }}
        >
          <option value="all">All targets</option>
          <option value="gyulab_private">GyuLab Private</option>
          <option value="gyulab_public">GyuLab Public</option>
          <option value="personal_cloud">Personal Cloud</option>
          <option value="school_server">School Server</option>
        </Select>
      </div>

      {isLoading ? (
        <div className="space-y-3">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<AlertCircle className="h-5 w-5" />}
          title="No deployments match"
          description="Try resetting your search or status filter."
        />
      ) : (
        <div className="space-y-3">
          {pagination.pageItems.map((dep) => {
            const expanded = expandedId === dep.id
            return (
              <Card key={dep.id}>
                <CardContent className="space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5 min-w-0">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <Link
                          to={`/projects/${dep.projectName}`}
                          className="font-mono text-base font-semibold text-foreground hover:text-primary"
                        >
                          {dep.projectName}
                        </Link>
                        <Badge variant="outline" className="font-mono">
                          {dep.version}
                        </Badge>
                        {dep.targetType && (
                          <Badge variant={dep.targetType === 'personal_cloud' ? 'info' : dep.targetType === 'school_server' ? 'warning' : 'default'}>
                            {dep.targetType === 'personal_cloud'
                              ? 'Personal Cloud'
                              : dep.targetType === 'school_server'
                                ? 'School Server'
                                : dep.targetType === 'gyulab_public'
                                  ? 'GyuLab Public'
                                  : 'Home Server'}
                            {dep.targetName && dep.targetName !== 'home-server' ? ` · ${dep.targetName}` : ''}
                          </Badge>
                        )}
                        {dep.profileName && <Badge variant="outline">{dep.profileName}</Badge>}
                        {dep.isCurrent && <Badge variant="healthy">CURRENT</Badge>}
                        <StatusIndicator status={dep.status} />
                        {dep.trigger && (
                          <Badge
                            variant={
                              dep.trigger === 'auto'
                                ? 'info'
                                : dep.trigger === 'rollback'
                                  ? 'warning'
                                  : dep.trigger === 'system'
                                    ? 'outline'
                                    : 'default'
                            }
                          >
                            {dep.trigger === 'auto'
                              ? 'Auto (GitHub Actions)'
                              : dep.trigger === 'rollback'
                                ? 'Rollback'
                                : dep.trigger === 'system'
                                  ? 'Core'
                                  : 'Manual'}
                          </Badge>
                        )}
                        <span className="font-mono text-xs text-muted-foreground">{dep.branch}</span>
                      </div>
                      <p className="text-sm text-muted-foreground">
                        <span className="font-mono text-foreground">{dep.commitSha}</span> — {dep.commitMessage}
                      </p>
                      <p className="text-xs font-mono text-muted-foreground">
                        {dep.imageDigest || (dep.artifactSha256 ? `sha256:${dep.artifactSha256}` : '—')} · {formatDuration(dep.durationSeconds)} · by {dep.triggeredBy} · {formatRelativeTime(dep.startedAt)}
                        {dep.restoredFromVersion ? ` · rolled back from ${dep.restoredFromVersion}` : ''}
                      </p>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      {canManage && dep.canRollback && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setRollbackTarget(dep)}
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Rollback
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setExpandedId(expanded ? null : dep.id)}
                      >
                        {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                        Logs
                      </Button>
                    </div>
                  </div>

                  {dep.errorSummary && (
                    <div className="rounded-lg border border-status-danger/30 bg-status-danger/10 px-3.5 py-2.5 text-xs text-status-danger">
                      {dep.errorSummary}
                    </div>
                  )}

                  {expanded && (
                    <div className="rounded-lg border border-border bg-[#070709] p-3.5 font-mono text-xs text-zinc-300 space-y-1 overflow-x-auto max-h-72 overflow-y-auto">
                      {dep.logs.length === 0 ? (
                        <div className="text-zinc-500">No build or deployment logs captured for this record.</div>
                      ) : (
                        dep.logs.map((line, i) => (
                          <div key={i} className="whitespace-pre-wrap break-all">
                            {line}
                          </div>
                        ))
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            )
          })}

          <PaginationBar
            page={pagination.page}
            totalPages={pagination.totalPages}
            totalItems={pagination.totalItems}
            startIndex={pagination.startIndex}
            endIndex={pagination.endIndex}
            pageSize={pagination.pageSize}
            pageSizeOptions={[5, 10, 20]}
            onPageChange={pagination.setPage}
            onPageSizeChange={pagination.setPageSize}
          />
        </div>
      )}

      <ConfirmActionDialog
        open={Boolean(rollbackTarget)}
        onOpenChange={(o) => !o && setRollbackTarget(null)}
        title="Confirm Deployment Rollback"
        targetResource={rollbackTarget ? `${rollbackTarget.projectName} → ${rollbackTarget.version} (${rollbackTarget.commitSha})` : ''}
        impactDescription="Restores the verified container image and application source files for this version, then runs HTTP and HTTPS /health checks. Attached databases, persistent volumes, compose.yaml, and .env are preserved."
        backupStatus="Verified pre-deploy snapshot retained"
        variant="warning"
        confirmPhrase={rollbackTarget?.projectName}
        confirmLabel="Rollback"
        isPending={rollbackMutation.isPending}
        onConfirm={async () => {
          if (rollbackTarget) await rollbackMutation.mutateAsync(rollbackTarget)
        }}
      />
    </div>
  )
}
