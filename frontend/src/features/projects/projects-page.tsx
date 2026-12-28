import {
  Database,
  FlaskConical,
  FolderGit2,
  LayoutGrid,
  List,
  Lock,
  Plus,
  Rocket,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { PermissionGuard, useCurrentUser } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { CreateProjectDialog } from '@/features/projects/create-project-dialog'
import { useProjectsQuery } from '@/features/projects/use-projects'
import { ProjectAccessLink, projectAccessUrl } from '@/features/projects/project-access-link'
import { canAccessProject } from '@/lib/permissions'
import { cn, formatRelativeTime } from '@/lib/utils'
import type { ProjectStage, ProjectStatus } from '@/types/domain'

type SortKey = 'name' | 'status' | 'lastDeployedAt' | 'cpuPercent'

export function ProjectsPage() {
  const user = useCurrentUser()
  const { data: projects = [], isLoading, isError, refetch } = useProjectsQuery()
  const [searchParams, setSearchParams] = useSearchParams()
  const [view, setView] = useState<'grid' | 'table'>('grid')
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | ProjectStatus>('all')
  const [stageFilter, setStageFilter] = useState<'all' | ProjectStage>('all')
  const [sortKey, setSortKey] = useState<SortKey>('name')
  const [manualCreateOpen, setManualCreateOpen] = useState(false)

  const createOpen = manualCreateOpen || searchParams.get('create') === '1'
  const handleCreateOpenChange = (open: boolean) => {
    setManualCreateOpen(open)
    if (!open && searchParams.get('create') === '1') {
      const next = new URLSearchParams(searchParams)
      next.delete('create')
      setSearchParams(next, { replace: true })
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return projects
      .filter((p) => canAccessProject(user, p.name))
      .filter((p) => {
        const stage = p.stage ?? 'production'
        if (statusFilter !== 'all' && p.status !== statusFilter) return false
        if (stageFilter !== 'all' && stage !== stageFilter) return false
        if (!q) return true
        return (
          p.name.toLowerCase().includes(q) ||
          stage.includes(q) ||
          p.domain.toLowerCase().includes(q) ||
          projectAccessUrl(p).toLowerCase().includes(q) ||
          p.framework.toLowerCase().includes(q) ||
          p.description.toLowerCase().includes(q)
        )
      })
      .sort((a, b) => {
        switch (sortKey) {
          case 'cpuPercent':
            return b.cpuPercent - a.cpuPercent
          case 'lastDeployedAt':
            return new Date(b.lastDeployedAt).getTime() - new Date(a.lastDeployedAt).getTime()
          case 'status':
            return a.status.localeCompare(b.status)
          case 'name':
          default:
            return a.name.localeCompare(b.name)
        }
      })
  }, [projects, user, query, statusFilter, stageFilter, sortKey])

  const pagination = usePagination(filtered, 6)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Projects"
        description="Manage private cloud applications, internal domains, and attached database bridges."
        actions={
          <PermissionGuard permission="projects:create">
            <Button onClick={() => setManualCreateOpen(true)}>
              <Plus className="h-4 w-4" />
              New Project
            </Button>
          </PermissionGuard>
        }
      />

      {/* Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[240px]">
          <SearchInput
            value={query}
            onChange={(v) => {
              setQuery(v)
              pagination.setPage(1)
            }}
            placeholder="Filter projects..."
          />

          <Select
            aria-label="Filter by stage"
            value={stageFilter}
            onChange={(e) => {
              setStageFilter(e.target.value as 'all' | ProjectStage)
              pagination.setPage(1)
            }}
          >
            <option value="all">All stages</option>
            <option value="production">Production</option>
            <option value="test">Test</option>
          </Select>

          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as 'all' | ProjectStatus)
              pagination.setPage(1)
            }}
          >
            <option value="all">All statuses</option>
            <option value="running">Running</option>
            <option value="degraded">Degraded</option>
            <option value="stopped">Stopped</option>
            <option value="error">Error</option>
          </Select>

          <Select
            aria-label="Sort projects"
            value={sortKey}
            onChange={(e) => setSortKey(e.target.value as SortKey)}
          >
            <option value="name">Sort: Name</option>
            <option value="lastDeployedAt">Sort: Last deployed</option>
            <option value="cpuPercent">Sort: CPU usage</option>
            <option value="status">Sort: Status</option>
          </Select>
        </div>

        <div className="flex h-9 items-center rounded-lg border border-border bg-surface p-0.5">
          <button
            type="button"
            onClick={() => setView('grid')}
            className={cn(
              'flex h-7 w-8 items-center justify-center rounded-md transition-colors cursor-pointer',
              view === 'grid' ? 'bg-card text-foreground shadow-2xs border border-border' : 'text-muted-foreground hover:text-foreground',
            )}
            aria-label="Grid view"
          >
            <LayoutGrid className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => setView('table')}
            className={cn(
              'flex h-7 w-8 items-center justify-center rounded-md transition-colors cursor-pointer',
              view === 'table' ? 'bg-card text-foreground shadow-2xs border border-border' : 'text-muted-foreground hover:text-foreground',
            )}
            aria-label="Table view"
          >
            <List className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Content */}
      {isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-44" />
          ))}
        </div>
      ) : isError ? (
        <Card className="p-8 text-center space-y-3">
          <p className="text-sm font-medium text-foreground">Unable to load projects</p>
          <Button size="sm" onClick={() => void refetch()}>
            Retry
          </Button>
        </Card>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 className="h-5 w-5" />}
          title="No projects match your filters"
          description="Try clearing your search query or create a new simulated project."
          action={
            <Button size="sm" variant="outline" onClick={() => { setQuery(''); setStatusFilter('all'); setStageFilter('all') }}>
              Reset filters
            </Button>
          }
        />
      ) : view === 'grid' ? (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {pagination.pageItems.map((project) => (
              <Card
                key={project.id}
                className="group h-full p-5 transition-colors hover:border-border-strong flex flex-col justify-between gap-4"
              >
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2.5">
                    <div className="min-w-0">
                      <Link
                        to={`/projects/${project.name}`}
                        className="font-mono text-base font-semibold text-foreground hover:text-primary transition-colors truncate block"
                      >
                        {project.name}
                      </Link>
                      <ProjectAccessLink project={project} compact className="text-muted-foreground hover:text-primary transition-colors mt-1 max-w-full" />
                    </div>
                    <StatusIndicator status={project.status} />
                  </div>
                  <Link
                    to={`/projects/${project.name}`}
                    className="block text-sm text-muted-foreground line-clamp-2 leading-relaxed hover:text-foreground/90 transition-colors"
                  >
                    {project.description}
                  </Link>
                </div>

                <div className="space-y-3 pt-3 border-t border-border">
                  <div className="flex flex-wrap items-center gap-1.5">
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
                    <Badge variant="default">{project.framework}</Badge>
                    <Badge variant="outline" className="font-mono">
                      :{project.internalPort}
                    </Badge>
                    <Badge variant={project.visibility === 'public' ? 'warning' : 'outline'}>
                      {project.visibility === 'private' && <Lock className="h-3 w-3" />}
                      {project.visibility}
                    </Badge>
                    {project.databases.map((db) => (
                      <Badge
                        key={db.id}
                        variant={db.attached ? 'info' : 'warning'}
                        className="font-mono"
                      >
                        <Database className="h-3 w-3" />
                        {db.engine}
                        {!db.attached ? ' (off)' : ''}
                      </Badge>
                    ))}
                  </div>
                  <div className="flex items-center justify-between text-xs text-muted-foreground font-mono tabular-nums">
                    <span>
                      CPU {project.cpuPercent.toFixed(1)}% · {project.memoryMb} MB
                    </span>
                    <Link
                      to={`/projects/${project.name}`}
                      className="hover:text-foreground transition-colors"
                    >
                      {formatRelativeTime(project.lastDeployedAt)}
                    </Link>
                  </div>
                </div>
              </Card>
            ))}
          </div>

          <PaginationBar
            page={pagination.page}
            totalPages={pagination.totalPages}
            totalItems={pagination.totalItems}
            startIndex={pagination.startIndex}
            endIndex={pagination.endIndex}
            pageSize={pagination.pageSize}
            pageSizeOptions={[6, 12, 24]}
            onPageChange={pagination.setPage}
            onPageSizeChange={pagination.setPageSize}
          />
        </div>
      ) : (
        <div className="space-y-3">
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Project</th>
                    <th className="px-4 py-3">Stage</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Stack</th>
                    <th className="px-4 py-3">Domain</th>
                    <th className="px-4 py-3">Databases</th>
                    <th className="px-4 py-3 text-right">Port</th>
                    <th className="px-4 py-3 text-right">CPU / RAM</th>
                    <th className="px-4 py-3 text-right">Deployed</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((project) => (
                    <tr key={project.id} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 max-w-[280px]">
                        <Link
                          to={`/projects/${project.name}`}
                          className="font-mono font-medium text-foreground hover:text-primary transition-colors"
                        >
                          {project.name}
                        </Link>
                        <p className="text-xs text-muted-foreground truncate mt-0.5">
                          {project.description}
                        </p>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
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
                      </td>
                      <td className="px-4 py-3">
                        <StatusIndicator status={project.status} />
                      </td>
                      <td className="px-4 py-3 text-muted-foreground whitespace-nowrap">{project.framework}</td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <ProjectAccessLink project={project} compact icon={false} className="text-muted-foreground hover:text-primary transition-colors" />
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-1.5">
                          {project.databases.length === 0 ? (
                            <span className="text-muted-foreground">—</span>
                          ) : (
                            project.databases.map((db) => (
                              <Badge
                                key={db.id}
                                variant={db.attached ? 'info' : 'warning'}
                                className="font-mono"
                              >
                                {db.engine}
                              </Badge>
                            ))
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-muted-foreground">
                        {project.internalPort}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-muted-foreground whitespace-nowrap">
                        {project.cpuPercent.toFixed(1)}% / {project.memoryMb}M
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {formatRelativeTime(project.lastDeployedAt)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <PaginationBar
            page={pagination.page}
            totalPages={pagination.totalPages}
            totalItems={pagination.totalItems}
            startIndex={pagination.startIndex}
            endIndex={pagination.endIndex}
            pageSize={pagination.pageSize}
            pageSizeOptions={[6, 12, 24]}
            onPageChange={pagination.setPage}
            onPageSizeChange={pagination.setPageSize}
          />
        </div>
      )}

      <CreateProjectDialog open={createOpen} onOpenChange={handleCreateOpenChange} />
    </div>
  )
}
