import { useQuery } from '@tanstack/react-query'
import { Database, Lock, Network, Shield } from 'lucide-react'
import { useMemo, useState } from 'react'
import { resourcesApi } from '@/api/resources-client'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { useProjectsQuery } from '@/features/projects/use-projects'

export function NetworkingPage() {
  const { data: servers, isError: serverUnavailable } = useQuery({
    queryKey: ['servers'],
    queryFn: resourcesApi.listServers,
  })
  const server = servers?.[0]
  const meshConnected = !serverUnavailable && Boolean(server?.tailscaleIp)
  const { data: projects = [], isLoading: loadingProjects } = useProjectsQuery()
  const { data: databases = [], isLoading: loadingDbs } = useQuery({
    queryKey: ['databases'],
    queryFn: resourcesApi.listDatabases,
  })
  const [query, setQuery] = useState('')

  const isLoading = loadingProjects || loadingDbs

  const networks = useMemo(() => {
    const all = [
      {
        name: 'gyulab-proxy',
        driver: 'bridge',
        scope: 'local',
        isolation: 'shared-ingress',
        services: ['gyulab-nginx', 'gyulab-bind9'],
        healthy: true,
      },
      ...projects.map((p) => ({
        name: p.networkName,
        driver: 'bridge (internal)',
        scope: 'project-owned',
        isolation: 'isolated',
        services: [p.containerName],
        healthy: p.status === 'running',
      })),
      ...databases
        .filter((d) => d.status !== 'deleted')
        .map((d) => ({
          name: d.networkName,
          driver: 'bridge (internal)',
          scope: 'db-bridge',
          isolation: d.attached ? 'attached' : 'detached',
          services: d.attached ? [`gyulab-app-${d.projectName}`, d.host] : [d.host],
          healthy: d.attached,
        })),
    ]
    const q = query.trim().toLowerCase()
    if (!q) return all
    return all.filter(
      (n) =>
        n.name.toLowerCase().includes(q) ||
        n.scope.toLowerCase().includes(q) ||
        n.services.some((s) => s.toLowerCase().includes(q)),
    )
  }, [projects, databases, query])

  const pagination = usePagination(networks, 6)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Networking"
        description="Docker bridge isolation, per-project database networks, and Tailscale private mesh status."
        badge={
          <Badge variant={meshConnected ? 'healthy' : 'outline'} className="font-mono">
            Tailscale Mesh · {meshConnected ? 'Connected' : 'Status unavailable'}
          </Badge>
        }
      />

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Shield className="h-4 w-4 text-status-healthy" />
            <span>Tailscale Node</span>
          </div>
          <p className="font-mono text-base font-semibold text-foreground">{server?.tailscaleIp || 'Unavailable'}</p>
          <p className="text-xs text-muted-foreground">{server?.hostname ?? 'GyuLab'} · encrypted WireGuard mesh</p>
        </Card>
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Lock className="h-4 w-4 text-primary" />
            <span>Isolated Project Bridges</span>
          </div>
          <p className="font-mono text-base font-semibold tabular-nums text-foreground">{projects.length}</p>
          <p className="text-xs text-muted-foreground">Zero direct host exposure for app ports</p>
        </Card>
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Database className="h-4 w-4 text-status-info" />
            <span>Active DB Bridges</span>
          </div>
          <p className="font-mono text-base font-semibold tabular-nums text-foreground">
            {databases.filter((d) => d.attached).length} / {databases.filter((d) => d.status !== 'deleted').length}
          </p>
          <p className="text-xs text-muted-foreground">Shared engine joins project bridge live</p>
        </Card>
      </div>

      <div className="flex items-center gap-2.5">
        <SearchInput
          value={query}
          onChange={(v) => {
            setQuery(v)
            pagination.setPage(1)
          }}
          placeholder="Search networks or connected services..."
        />
      </div>

      <div className="space-y-3">
        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Network className="h-4 w-4 text-muted-foreground" />
              Docker Networks
            </CardTitle>
            <Badge variant="outline" className="font-mono">
              {networks.length} networks
            </Badge>
          </CardHeader>
          {isLoading ? (
            <CardContent>
              <Skeleton className="h-56 w-full" />
            </CardContent>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Network Name</th>
                    <th className="px-4 py-3">Scope</th>
                    <th className="px-4 py-3">Driver</th>
                    <th className="px-4 py-3">Isolation</th>
                    <th className="px-4 py-3">Connected Services</th>
                    <th className="px-4 py-3 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((net) => (
                    <tr key={net.name} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 font-mono font-medium text-foreground whitespace-nowrap">{net.name}</td>
                      <td className="px-4 py-3 text-muted-foreground whitespace-nowrap">{net.scope}</td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">{net.driver}</td>
                      <td className="px-4 py-3">
                        <Badge
                          variant={
                            net.isolation === 'detached'
                              ? 'warning'
                              : net.isolation === 'shared-ingress'
                                ? 'default'
                                : 'info'
                          }
                        >
                          {net.isolation}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                        {net.services.join(', ')}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <StatusIndicator status={net.healthy ? 'healthy' : 'degraded'} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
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
    </div>
  )
}
