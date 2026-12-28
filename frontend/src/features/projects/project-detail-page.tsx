import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { usersApi } from '@/api/auth-client'
import {
  Archive,
  ArrowLeft,
  ChevronDown,
  Copy,
  ChevronLeft,
  ChevronRight,
  Database,
  ExternalLink,
  FlaskConical,
  GitBranch,
  KeyRound,
  Link2,
  MoreHorizontal,
  Network,
  Play,
  RefreshCw,
  Rocket,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Unlink2,
  Users,
} from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { PermissionGuard, usePermission, useProjectAccess } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import { Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import {
  DatabaseCredentialsDialog,
  type DatabaseCredentialTarget,
} from '@/features/databases/database-credentials-dialog'
import { ProjectGitDeploymentTab } from '@/features/projects/project-git-deployment-tab'
import { ProjectProfilesTab } from '@/features/projects/project-profiles-tab'
import { ProjectRemoteMigrationsCard } from '@/features/projects/project-remote-migrations'
import { ProjectTransferCard } from '@/features/projects/project-transfer-card'
import { ProjectStorageTab } from '@/features/projects/project-storage-tab'
import { ProjectWorkspaceTab } from '@/features/projects/project-workspace-tab'
import { ProjectAccessLink } from '@/features/projects/project-access-link'
import { ProjectVisibilityCard } from '@/features/projects/project-visibility-card'
import { ProjectShowcaseCard } from '@/features/projects/project-showcase-card'
import {
  useDeleteProjectMutation,
  useProjectActionMutation,
  useProjectLogsQuery,
  useProjectQuery,
  useToggleDatabaseAttachmentMutation,
  useUpdateProjectStageMutation,
} from '@/features/projects/use-projects'
import { DB_ADMIN_TOOLS } from '@/lib/db-admin-links'
import { ROLE_LABELS } from '@/lib/permissions'
import { cn, formatRelativeTime } from '@/lib/utils'
import { useAuthStore } from '@/stores/auth-store'

const ProjectArchitectureCanvas = lazy(() =>
  import('@/features/architecture/project-architecture-canvas').then((m) => ({
    default: m.ProjectArchitectureCanvas,
  })),
)

type TabId =
  | 'overview'
  | 'architecture'
  | 'deployments'
  | 'profiles'
  | 'workspace'
  | 'databases'
  | 'domains'
  | 'showcase'
  | 'logs'
  | 'settings'
  | 'storage'

const tabs: { id: TabId; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'architecture', label: 'Architecture' },
  { id: 'deployments', label: 'Git & Deployment' },
  { id: 'profiles', label: 'Deployment Profiles' },
  { id: 'workspace', label: 'AI Workspace' },
  { id: 'databases', label: 'Databases' },
  { id: 'domains', label: 'Domains & Network' },
  { id: 'showcase', label: 'Showcase' },
  { id: 'logs', label: 'Logs' },
  { id: 'settings', label: 'Settings' },
  { id: 'storage', label: 'Storage' },
]

export function ProjectDetailPage() {
  const { projectName } = useParams()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const canManageProjects = usePermission('projects:manage')
  const canDeleteProjects = usePermission('projects:delete')
  const canViewDeployments = usePermission('deployments:view')
  const canViewDatabases = usePermission('databases:view')
  const canViewCredentials = usePermission('databases:credentials:view')
  const canManageDatabases = usePermission('databases:manage')
  const hasProjectAccess = useProjectAccess(projectName)

  const visibleTabs = useMemo(
    () =>
      tabs.filter((tab) => {
        if (tab.id === 'deployments' || tab.id === 'profiles') return canViewDeployments
        if (tab.id === 'databases') return canViewDatabases
        if (tab.id === 'showcase') return canManageProjects
        if (tab.id === 'storage') return canManageProjects
        if (tab.id === 'settings') return canDeleteProjects
        return true
      }),
    [canViewDeployments, canViewDatabases, canManageProjects, canDeleteProjects],
  )

  const rawTabParam = searchParams.get('tab')
  const tabParam = (
    rawTabParam === 'git'
      ? 'deployments'
      : rawTabParam === 'networking'
        ? 'domains'
        : rawTabParam === 'env'
          ? 'overview'
          : rawTabParam === 'development-db'
            ? 'workspace'
            : rawTabParam
  ) as TabId | null
  const activeTab: TabId = visibleTabs.some((t) => t.id === tabParam) ? (tabParam as TabId) : 'overview'
  const workspaceInitialSection = rawTabParam === 'development-db' ? 'development-db' : 'sandbox'

  const { data: project, isLoading, isError, error, isFetching, refetch: refreshProject } = useProjectQuery(projectName)
  const actionMutation = useProjectActionMutation(project?.id ?? '', project?.name)
  const toggleDbMutation = useToggleDatabaseAttachmentMutation(project?.id ?? '')
  const stageMutation = useUpdateProjectStageMutation(project?.id ?? '')
  const deleteMutation = useDeleteProjectMutation()
  const { data: logs = [] } = useProjectLogsQuery(activeTab === 'logs' ? project?.id : undefined)

  const [rollbackOpen, setRollbackOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [credTarget, setCredTarget] = useState<DatabaseCredentialTarget | null>(null)
  const [showInjectedEnv, setShowInjectedEnv] = useState(false)
  const tabStripRef = useRef<HTMLDivElement | null>(null)
  const [canScrollLeft, setCanScrollLeft] = useState(false)
  const [canScrollRight, setCanScrollRight] = useState(false)

  const updateTabScrollState = useCallback(() => {
    const el = tabStripRef.current
    if (!el) return
    setCanScrollLeft(el.scrollLeft > 2)
    setCanScrollRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 2)
  }, [])

  useEffect(() => {
    updateTabScrollState()
    const el = tabStripRef.current
    if (!el) return
    const ro = new ResizeObserver(updateTabScrollState)
    ro.observe(el)
    window.addEventListener('resize', updateTabScrollState)
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', updateTabScrollState)
    }
  }, [updateTabScrollState, visibleTabs.length])

  const scrollTabs = (delta: number) => {
    tabStripRef.current?.scrollBy({ left: delta, behavior: 'smooth' })
  }
  const [logQuery, setLogQuery] = useState('')
  const [logLevel, setLogLevel] = useState<'ALL' | 'INFO' | 'WARN' | 'ERROR' | 'DEBUG'>('ALL')
  const users = useAuthStore((s) => s.users)
  const projectAssignments = useAuthStore((s) => s.projectAssignments)
  const setUsers = useAuthStore((s) => s.setUsers)

  const setTab = (id: TabId) => {
    setSearchParams({ tab: id }, { replace: true })
  }

  const envPagination = usePagination(project?.envVars ?? [], 8)

  const filteredLogs = useMemo(
    () =>
      logs.filter((l) => {
        if (logLevel !== 'ALL' && l.level !== logLevel) return false
        if (!logQuery.trim()) return true
        return l.message.toLowerCase().includes(logQuery.toLowerCase()) || l.service.toLowerCase().includes(logQuery.toLowerCase())
      }),
    [logs, logLevel, logQuery],
  )

  if (projectName && !hasProjectAccess) {
    return (
      <Navigate
        to="/403"
        replace
        state={{ from: `/projects/${projectName}`, requiredPermission: 'project:assigned' }}
      />
    )
  }

  if (isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-12 w-72" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-80 w-full" />
      </div>
    )
  }

  if (isError || !project) {
    return (
      <Card className="p-8 text-center space-y-3">
        <p className="text-base font-semibold text-foreground">Project not found</p>
        <p className="text-sm text-muted-foreground">{error?.message ?? `No project named "${projectName}"`}</p>
        <Button size="sm" variant="outline" asChild>
          <Link to="/projects">
            <ArrowLeft className="h-4 w-4" />
            Back to Projects
          </Link>
        </Button>
      </Card>
    )
  }

  const registeredDatabases = project.databases.filter((database) => database.status !== 'deleted')
  const hasRegisteredDatabases = registeredDatabases.length > 0

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1.5 min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="font-mono text-2xl font-semibold tracking-tight text-foreground">{project.name}</h1>
            <StatusIndicator status={project.status} />
            {canManageProjects ? (
              <button
                type="button"
                disabled={stageMutation.isPending}
                onClick={() =>
                  stageMutation.mutate((project.stage ?? 'production') === 'test' ? 'production' : 'test')
                }
                title="Click to switch between Production and Test"
                className="inline-flex cursor-pointer transition-opacity hover:opacity-80 disabled:opacity-50"
              >
                {(project.stage ?? 'production') === 'test' ? (
                  <Badge variant="warning">
                    <FlaskConical className="h-3 w-3" />
                    Test
                  </Badge>
                ) : (
                  <Badge variant="info">
                    <Rocket className="h-3 w-3" />
                    Production
                  </Badge>
                )}
              </button>
            ) : (project.stage ?? 'production') === 'test' ? (
              <Badge variant="warning">
                <FlaskConical className="h-3 w-3" />
                Test
              </Badge>
            ) : (
              <Badge variant="info">
                <Rocket className="h-3 w-3" />
                Production
              </Badge>
            )}
            <Badge variant="default">{project.framework}</Badge>
            <Badge variant={project.visibility === 'public' ? 'warning' : 'outline'} className="font-mono">
              {project.visibility}
            </Badge>
          </div>
          <p className="text-sm text-muted-foreground">{project.description}</p>
          <div className="flex flex-col items-start gap-1 pt-0.5">
            <ProjectAccessLink project={project} className="text-primary hover:underline" />
            {project.repoUrl && (
              <a
                href={project.repoUrl}
                target="_blank"
                rel="noopener noreferrer"
                title={`Open ${project.repoUrl}`}
                className="inline-flex items-center gap-1.5 font-mono text-xs text-muted-foreground hover:text-foreground transition-colors"
              >
                <GitBranch className="h-3.5 w-3.5 shrink-0" />
                <span>{project.repoUrl.replace(/^https?:\/\//, '')}</span>
                <ExternalLink className="h-3 w-3 shrink-0" />
              </a>
            )}
          </div>
        </div>

        {canManageProjects && (
          <div className="flex flex-wrap items-center gap-2">
            {project.status === 'running' ? (
              <Button
                size="sm"
                variant="outline"
                disabled={actionMutation.isPending}
                onClick={() => actionMutation.mutate('stop')}
              >
                <Square className="h-3.5 w-3.5" />
                Stop
              </Button>
            ) : (
              <Button
                size="sm"
                variant="outline"
                disabled={actionMutation.isPending}
                onClick={() => actionMutation.mutate('start')}
              >
                <Play className="h-3.5 w-3.5" />
                Start
              </Button>
            )}
            <Button
              size="sm"
              variant="outline"
              disabled={actionMutation.isPending}
              onClick={() => actionMutation.mutate('restart')}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Restart
            </Button>
            <Button
              size="sm"
              disabled={actionMutation.isPending}
              onClick={() => actionMutation.mutate('redeploy')}
            >
              Redeploy
            </Button>
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <Button size="icon-sm" variant="outline" aria-label="More project actions" disabled={actionMutation.isPending}>
                  <MoreHorizontal className="h-4 w-4" />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content
                  align="end"
                  sideOffset={6}
                  className="z-50 min-w-[170px] rounded-lg border border-border-strong bg-popover p-1 text-popover-foreground shadow-xl"
                >
                  <DropdownMenu.Item
                    onSelect={() => actionMutation.mutate('backup')}
                    className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-xs font-medium outline-none hover:bg-accent"
                  >
                    <Archive className="h-3.5 w-3.5 text-muted-foreground" />
                    Create Backup
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    onSelect={() => setRollbackOpen(true)}
                    className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-xs font-medium outline-none hover:bg-accent"
                  >
                    <RotateCcw className="h-3.5 w-3.5 text-muted-foreground" />
                    Rollback Image
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          </div>
        )}
      </div>

      {/* Scrollable Tab Strip with Left/Right Controls & Wheel Horizontal Scroll */}
      <div className="relative flex items-center border-b border-border">
        {canScrollLeft && (
          <button
            type="button"
            aria-label="Scroll tabs left"
            onClick={() => scrollTabs(-240)}
            className="z-10 flex h-9 w-8 shrink-0 items-center justify-center bg-gradient-to-r from-background via-background/95 to-transparent text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
        )}
        <div
          ref={tabStripRef}
          onScroll={updateTabScrollState}
          onWheel={(e) => {
            if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && tabStripRef.current) {
              tabStripRef.current.scrollLeft += e.deltaY
            }
          }}
          className="flex flex-1 items-center gap-1 overflow-x-auto scrollbar-none scroll-smooth"
        >
          {visibleTabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setTab(tab.id)}
              className={cn(
                '-mb-px shrink-0 border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors cursor-pointer whitespace-nowrap',
                activeTab === tab.id
                  ? 'border-primary text-foreground'
                  : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>
        {canScrollRight && (
          <button
            type="button"
            aria-label="Scroll tabs right"
            onClick={() => scrollTabs(240)}
            className="z-10 flex h-9 w-8 shrink-0 items-center justify-center bg-gradient-to-l from-background via-background/95 to-transparent text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        )}
      </div>

      {/* Tab Content */}
      {activeTab === 'overview' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle>Service Summary</CardTitle>
                <Badge variant="outline" className="font-mono">
                  {project.imageTag}
                </Badge>
              </CardHeader>
              <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
                <InfoRow label="Container" value={project.containerName} mono />
                <InfoRow label="Runtime" value={project.runtime} />
                <InfoRow label="Internal Port" value={String(project.internalPort)} mono />
                <InfoRow label="Private Network" value={project.networkName} mono />
                <InfoRow label="Git Branch" value={`${project.gitBranch || '—'}${project.gitCommit ? ` (${project.gitCommit})` : ''}`} mono />
                <InfoRow label="CPU / Memory" value={`${project.cpuPercent.toFixed(1)}% · ${project.memoryMb} / ${project.memoryLimitMb} MB`} mono />
                <InfoRow label="Last Deployed" value={formatRelativeTime(project.lastDeployedAt)} />
                <InfoRow label="Last Backup" value={project.lastBackupAt ? formatRelativeTime(project.lastBackupAt) : 'None yet'} />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Attached Databases</CardTitle>
                <button
                  type="button"
                  onClick={() => setTab('architecture')}
                  className="text-xs font-medium text-primary hover:underline cursor-pointer"
                >
                  View canvas
                </button>
              </CardHeader>
              <CardContent className="space-y-3">
                {project.databases.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No databases registered for this project.</p>
                ) : (
                  project.databases.map((db) => (
                    <div key={db.id} className="rounded-lg border border-border bg-surface p-3 space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-sm font-medium text-foreground">
                          {db.engine} / {db.databaseName}
                        </span>
                        <Badge variant={db.attached ? 'healthy' : 'warning'}>
                          {db.attached ? 'Attached' : 'Detached'}
                        </Badge>
                      </div>
                      <p className="font-mono text-xs text-muted-foreground">{db.networkName}</p>
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
          </div>

          {canViewCredentials && (
            <Card className="overflow-hidden">
              <CardHeader className="flex-wrap">
                <button
                  type="button"
                  onClick={() => setShowInjectedEnv((v) => !v)}
                  className="flex items-center gap-2 text-left cursor-pointer"
                >
                  <CardTitle>Injected Environment Variables</CardTitle>
                  <Badge variant="outline" className="font-mono">{project.envVars.length}</Badge>
                  <ChevronDown className={cn('h-4 w-4 text-muted-foreground transition-transform', showInjectedEnv && 'rotate-180')} />
                </button>
                <span className="text-xs text-muted-foreground">
                  Manage custom variables in{' '}
                  <button type="button" onClick={() => setTab('profiles')} className="text-primary hover:underline cursor-pointer">
                    Deployment Profiles
                  </button>
                </span>
              </CardHeader>
              {showInjectedEnv && (
                <CardContent className="space-y-3 pt-0">
                  {project.envVars.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No injected database environment variables yet.</p>
                  ) : (
                    <>
                      <div className="overflow-x-auto rounded-lg border border-border">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-border bg-surface text-muted-foreground">
                            <tr>
                              <th className="px-3.5 py-2.5">Key</th>
                              <th className="px-3.5 py-2.5">Value (Masked)</th>
                              <th className="px-3.5 py-2.5">Source</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border">
                            {envPagination.pageItems.map((env) => (
                              <tr key={env.key} className="hover:bg-accent/40 transition-colors">
                                <td className="px-3.5 py-2 font-mono font-medium text-foreground whitespace-nowrap">{env.key}</td>
                                <td className="px-3.5 py-2 font-mono text-muted-foreground break-all">{env.maskedValue}</td>
                                <td className="px-3.5 py-2">
                                  <Badge variant={env.source === 'injected' ? 'info' : 'default'}>{env.source}</Badge>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {envPagination.totalPages > 1 && (
                        <PaginationBar
                          page={envPagination.page}
                          totalPages={envPagination.totalPages}
                          totalItems={envPagination.totalItems}
                          startIndex={envPagination.startIndex}
                          endIndex={envPagination.endIndex}
                          pageSize={envPagination.pageSize}
                          pageSizeOptions={[8, 16, 32]}
                          onPageChange={envPagination.setPage}
                          onPageSizeChange={envPagination.setPageSize}
                        />
                      )}
                    </>
                  )}
                </CardContent>
              )}
            </Card>
          )}
        </div>
      )}

      {activeTab === 'architecture' && (
        <div className="space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-medium text-foreground">Interactive Project Architecture</h2>
              <p className="text-sm text-muted-foreground">
                Inspect ingress, Nginx TLS termination, container runtime, and isolated database bridges.
              </p>
            </div>
            <div className="flex items-center gap-3 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-status-healthy" /> App
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-status-info" /> Attached DB
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-status-warning" /> Detached DB
              </span>
            </div>
          </div>

          <Suspense fallback={<Skeleton className="h-[460px] w-full" />}>
            <ProjectArchitectureCanvas project={project} />
          </Suspense>
        </div>
      )}

      {activeTab === 'deployments' && <ProjectGitDeploymentTab project={project} />}
      {activeTab === 'storage' && <ProjectStorageTab key={project.id} project={project} />}

      {activeTab === 'profiles' && <ProjectProfilesTab key={project.id} project={project} />}

      {activeTab === 'workspace' && (
        <ProjectWorkspaceTab key={`${project.id}-${workspaceInitialSection}`} project={project} initialSection={workspaceInitialSection} />
      )}

      {activeTab === 'databases' && (
        <div className="space-y-4">
          <Card>
            <CardHeader className="flex-wrap">
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-primary" />
                <CardTitle>Managed Databases</CardTitle>
                <Badge variant="outline" className="font-mono">{project.databases.length}</Badge>
              </div>
              <span className="text-xs text-muted-foreground">
                Detach before password rotation, restore, or deletion
              </span>
            </CardHeader>
            <CardContent>
              {project.databases.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border bg-surface/50 px-4 py-8 text-center text-xs text-muted-foreground">
                  No managed databases attached to this project yet.
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                  {project.databases.map((db) => {
                    const engineLabel =
                      db.engine === 'postgres' ? 'PostgreSQL' : db.engine === 'mysql' ? 'MySQL' : 'MongoDB'
                    return (
                      <div
                        key={db.id}
                        className="rounded-lg border border-border bg-surface p-4 transition-colors hover:border-border-strong flex flex-col justify-between gap-3.5"
                      >
                        <div className="space-y-2">
                          <div className="flex items-start justify-between gap-2.5">
                            <div className="min-w-0">
                              <p className="font-mono text-sm font-semibold text-foreground truncate">
                                {db.databaseName}
                              </p>
                              <p className="inline-flex items-center gap-1.5 font-mono text-xs text-muted-foreground mt-0.5 max-w-full truncate">
                                <Database className="h-3 w-3 text-status-info shrink-0" />
                                <span className="truncate">
                                  {db.host}:{db.port} · {db.networkName}
                                </span>
                              </p>
                            </div>
                            <StatusIndicator status={db.attached ? 'active' : 'detached'} />
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant="default">
                              {engineLabel} {db.version}
                            </Badge>
                            <Badge variant="info" className="font-mono">
                              {db.envPrefix}*
                            </Badge>
                            {db.backupVerified && <Badge variant="healthy">Verified Backup</Badge>}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                          <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                            {db.activeSessions} session(s) · {db.sizeMb} MB ·{' '}
                            {db.lastBackupAt ? formatRelativeTime(db.lastBackupAt) : 'No backup'}
                          </span>

                          {(canViewCredentials || canManageDatabases) && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <PermissionGuard permission="databases:credentials:view">
                                <Button size="sm" variant="outline" className="h-7 px-2.5 text-xs" asChild>
                                  <a
                                    href={DB_ADMIN_TOOLS[db.engine].url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    title={DB_ADMIN_TOOLS[db.engine].description}
                                  >
                                    {DB_ADMIN_TOOLS[db.engine].label}
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                </Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  className="h-7 px-2.5 text-xs"
                                  onClick={() =>
                                    setCredTarget({
                                      databaseId: db.databaseId,
                                      projectName: project.name,
                                      engine: db.engine,
                                      version: db.version,
                                      databaseName: db.databaseName,
                                      host: db.host,
                                      port: db.port,
                                      envPrefix: db.envPrefix,
                                      networkName: db.networkName,
                                    })
                                  }
                                >
                                  <KeyRound className="h-3 w-3" />
                                  Credentials
                                </Button>
                              </PermissionGuard>
                              <PermissionGuard permission="databases:manage">
                                <Button
                                  size="sm"
                                  variant="outline"
                                  className="h-7 px-2.5 text-xs"
                                  disabled={toggleDbMutation.isPending}
                                  onClick={() => toggleDbMutation.mutate({ attachmentId: db.id, attach: !db.attached })}
                                >
                                  {db.attached ? (
                                    <>
                                      <Unlink2 className="h-3 w-3" />
                                      Detach
                                    </>
                                  ) : (
                                    <>
                                      <Link2 className="h-3 w-3" />
                                      Attach
                                    </>
                                  )}
                                </Button>
                              </PermissionGuard>
                            </div>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </CardContent>
          </Card>

          <PermissionGuard permission="databases:manage">
            <ProjectRemoteMigrationsCard project={project} />
          </PermissionGuard>
        </div>
      )}

      {activeTab === 'domains' && (
        <div className="space-y-4">
          <ProjectVisibilityCard project={project} />
          <PermissionGuard permission="projects:manage">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-surface/60 px-4 py-3">
              <div className="flex items-center gap-2.5 min-w-0">
                <Sparkles className="h-4 w-4 text-primary shrink-0" />
                <div className="text-xs">
                  <span className="font-medium text-foreground">Public Showcase</span>
                  <span className="text-muted-foreground"> — Manage card details, screenshot thumbnail, and catalog listing in its dedicated tab.</span>
                </div>
              </div>
              <Button size="sm" variant="outline" onClick={() => setTab('showcase')}>
                Open Showcase Settings
              </Button>
            </div>
          </PermissionGuard>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Network className="h-4 w-4 text-primary" />
                Network Isolation
              </CardTitle>
              <Badge variant="outline" className="font-mono">{project.networkName}</Badge>
            </CardHeader>
            <CardContent className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-sm">
              <InfoRow label="Access Scope" value={project.visibility === 'private' ? 'Tailscale mesh' : 'Tunnel / Funnel'} />
              <InfoRow label="Container Port" value={`${project.internalPort}/tcp`} mono />
              <InfoRow label="Host Port" value={project.hostPort ? String(project.hostPort) : 'Proxied only'} mono />
              <InfoRow label="DB Bridges" value={project.databases.length ? project.databases.map((d) => `${d.engine} (${d.attached ? 'on' : 'off'})`).join(', ') : 'None'} mono />
            </CardContent>
          </Card>
        </div>
      )}

      {activeTab === 'showcase' && (
        <PermissionGuard permission="projects:manage">
          <ProjectShowcaseCard project={project} onOpenDomainsTab={() => setTab('domains')} />
        </PermissionGuard>
      )}

      {activeTab === 'logs' && (
        <Card className="overflow-hidden">
          <CardHeader className="flex-wrap">
            <CardTitle>Service Logs</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <SearchInput
                value={logQuery}
                onChange={setLogQuery}
                placeholder="Search logs..."
                className="w-48 min-w-[160px]"
              />
              <Select
                value={logLevel}
                onChange={(e) => setLogLevel(e.target.value as typeof logLevel)}
                aria-label="Log severity"
              >
                <option value="ALL">ALL</option>
                <option value="INFO">INFO</option>
                <option value="WARN">WARN</option>
                <option value="ERROR">ERROR</option>
                <option value="DEBUG">DEBUG</option>
              </Select>
              <Button
                variant="outline"
                onClick={() => {
                  const text = filteredLogs.map((l) => `${l.timestamp} [${l.level}] ${l.service}: ${l.message}`).join('\n')
                  void navigator.clipboard?.writeText(text)
                  toast.success('Copied visible service logs')
                }}
              >
                <Copy className="h-4 w-4" />
                Copy
              </Button>
            </div>
          </CardHeader>
          <div className="bg-[#070709] p-4 font-mono text-xs leading-relaxed text-zinc-300 overflow-auto max-h-80 space-y-1.5">
            {filteredLogs.length === 0 ? (
              <p className="text-zinc-500">No log lines match the filter.</p>
            ) : (
              filteredLogs.map((log) => (
                <div key={log.id} className="flex gap-3 whitespace-nowrap">
                  <span className="text-zinc-500 shrink-0">{new Date(log.timestamp).toLocaleTimeString('en-GB', { hour12: false })}</span>
                  <span
                    className={cn(
                      'w-12 shrink-0 font-semibold',
                      log.level === 'ERROR'
                        ? 'text-red-400'
                        : log.level === 'WARN'
                          ? 'text-amber-400'
                          : log.level === 'DEBUG'
                            ? 'text-zinc-400'
                            : 'text-blue-400',
                    )}
                  >
                    {log.level}
                  </span>
                  <span className="text-zinc-400 shrink-0">[{log.service}]</span>
                  <span>{log.message}</span>
                </div>
              ))
            )}
          </div>
        </Card>
      )}

      {activeTab === 'settings' && (
        <div className="space-y-4">
          {/* Member Access Control */}
          <Card className="overflow-hidden">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Users className="h-4 w-4 text-muted-foreground" />
                Project Access (Developers)
              </CardTitle>
              <Badge variant="info">Admin Only</Badge>
            </CardHeader>
            <div className="divide-y divide-border">
              {users.filter((u) => u.role !== 'admin').map((u) => {
                const allowed = (projectAssignments[u.id] ?? []).includes(project.name)
                return (
                  <div key={u.id} className="flex items-center justify-between gap-3 px-5 py-3.5 text-sm">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className={cn('font-medium', u.disabled ? 'text-muted-foreground line-through' : 'text-foreground')}>
                          {u.name}
                        </span>
                        <Badge variant="default">{ROLE_LABELS[u.role]}</Badge>
                        {u.disabled && <Badge variant="danger">Disabled</Badge>}
                      </div>
                      <p className="font-mono text-xs text-muted-foreground">{u.email}</p>
                    </div>
                    <label className="inline-flex items-center gap-2 cursor-pointer shrink-0 select-none">
                      <input
                        type="checkbox"
                        checked={allowed}
                        onChange={() => {
                          void usersApi.setProjectAccess(u.id, project.name, !allowed).then(() => usersApi.listUsers()).then(setUsers).then(() => toast.success('Project access updated')).catch((e: Error) => toast.error(e.message))
                        }}
                      />
                      <span className={cn('text-sm font-medium', allowed ? 'text-status-healthy' : 'text-muted-foreground')}>
                        {allowed ? 'Visible' : 'Hidden'}
                      </span>
                    </label>
                  </div>
                )
              })}
            </div>
          </Card>

          <ProjectTransferCard project={project} />

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-muted-foreground" />
                Danger Zone
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="space-y-1">
                <p className="text-sm font-medium text-foreground">Delete project</p>
                <p className="text-xs text-muted-foreground">
                  Deletes the application and routing after a verified backup. All registered databases must be removed separately using the database recovery safeguards.
                </p>
                {hasRegisteredDatabases && (
                  <p className="text-xs text-status-warning">
                    {registeredDatabases.length} registered {registeredDatabases.length === 1 ? 'database remains' : 'databases remain'}.{' '}
                    <button type="button" className="underline underline-offset-2" onClick={() => navigate('/databases')}>Manage databases</button>
                  </p>
                )}
              </div>
              <Button variant="destructive" onClick={() => { setDeleteOpen(true); void refreshProject() }}>
                <Trash2 className="h-4 w-4" />
                Delete Project
              </Button>
            </CardContent>
          </Card>
        </div>
      )}

      {/* Confirm Rollback */}
      <ConfirmActionDialog
        open={rollbackOpen}
        onOpenChange={setRollbackOpen}
        title="Confirm Deployment Rollback"
        targetResource={`${project.name} (${project.imageTag})`}
        impactDescription="Restores the previous verified application image. The current image is preserved before switching and the application is health-checked."
        backupStatus={project.canRollback ? 'Previous redeployment image available' : 'No completed redeployment backup'}
        safetyChecks={[{ label: 'Completed redeployment backup available', passed: Boolean(project.canRollback) }]}
        confirmPhrase={project.name}
        variant="warning"
        confirmLabel="Rollback"
        isPending={actionMutation.isPending}
        onConfirm={async () => {
          await actionMutation.mutateAsync('rollback')
          setRollbackOpen(false)
        }}
      />

      {/* Confirm Delete */}
      <ConfirmActionDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="Delete Project"
        targetResource={project.name}
        impactDescription="Deletes the registered application and its routing after creating a recovery backup."
        backupStatus={project.backupVerified ? 'Verified backup available' : 'Unverified'}
        safetyChecks={[
          { label: isFetching ? 'Checking current database registration…' : 'Project state refreshed from the server', passed: !isFetching },
          { label: hasRegisteredDatabases ? `Remove ${registeredDatabases.length} registered database(s) before deletion: ${registeredDatabases.map((db) => db.engine).join(', ')}` : 'No registered databases remain for this project', passed: !hasRegisteredDatabases && !isFetching },
        ]}
        confirmPhrase={project.name}
        confirmLabel="Delete Project"
        isPending={deleteMutation.isPending}
        onConfirm={async () => {
          await deleteMutation.mutateAsync({ id: project.id, confirmName: project.name })
          setDeleteOpen(false)
          navigate('/projects')
        }}
      />

      <DatabaseCredentialsDialog
        open={Boolean(credTarget)}
        onOpenChange={(o) => !o && setCredTarget(null)}
        target={credTarget}
      />
    </div>
  )
}

function InfoRow({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-lg border border-border bg-surface px-3.5 py-2.5 flex flex-col gap-0.5 min-w-0">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className={cn('text-sm text-foreground truncate', mono && 'font-mono text-xs')}>{value}</span>
    </div>
  )
}
