import { useQuery } from '@tanstack/react-query'
import { Box, ScrollText } from 'lucide-react'
import { useMemo, useState } from 'react'
import { resourcesApi } from '@/api/resources-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import type { ContainerInfo } from '@/types/resources'

export function ContainersPage() {
  const { data: containers = [], isLoading } = useQuery({
    queryKey: ['containers'],
    queryFn: resourcesApi.listContainers,
  })
  const [query, setQuery] = useState('')
  const [roleFilter, setRoleFilter] = useState<'all' | ContainerInfo['role']>('all')
  const [logContainer, setLogContainer] = useState<ContainerInfo | null>(null)

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return containers.filter((c) => {
      if (roleFilter !== 'all' && c.role !== roleFilter) return false
      if (!q) return true
      return (
        c.name.toLowerCase().includes(q) ||
        c.image.toLowerCase().includes(q) ||
        c.networks.some((n) => n.toLowerCase().includes(q))
      )
    })
  }, [containers, query, roleFilter])

  const pagination = usePagination(filtered, 6)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Containers"
        description="Docker container inventory, images, health checks, port mappings, and isolated networks."
        badge={
          <Badge variant="outline" className="font-mono">
            {containers.filter((c) => c.state === 'running').length} / {containers.length} running
          </Badge>
        }
      />

      <div className="flex flex-wrap items-center gap-2.5">
        <SearchInput
          value={query}
          onChange={(v) => {
            setQuery(v)
            pagination.setPage(1)
          }}
          placeholder="Search containers, images, networks..."
        />
        <Select
          aria-label="Filter by role"
          value={roleFilter}
          onChange={(e) => {
            setRoleFilter(e.target.value as 'all' | ContainerInfo['role'])
            pagination.setPage(1)
          }}
        >
          <option value="all">All roles</option>
          <option value="app">Application</option>
          <option value="database">Database</option>
          <option value="proxy">Reverse Proxy</option>
          <option value="dns">DNS</option>
        </Select>
      </div>

      {isLoading ? (
        <Skeleton className="h-72 w-full" />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Box className="h-5 w-5" />}
          title="No matching containers"
          description="Try clearing your search query or role filter."
        />
      ) : (
        <div className="space-y-3">
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Container</th>
                    <th className="px-4 py-3">Health</th>
                    <th className="px-4 py-3">Image</th>
                    <th className="px-4 py-3">Ports</th>
                    <th className="px-4 py-3 text-right">CPU / RAM</th>
                    <th className="px-4 py-3 text-right">Uptime</th>
                    <th className="px-4 py-3 text-right">Logs</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((c) => (
                    <tr key={c.id} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <Box className="h-4 w-4 text-muted-foreground shrink-0" />
                          <span className="font-mono font-medium text-foreground">{c.name}</span>
                          <Badge variant="default">{c.role}</Badge>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <StatusIndicator status={c.health} />
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">{c.image}</td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {c.ports.join(', ')}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-muted-foreground whitespace-nowrap">
                        {c.cpuPercent.toFixed(1)}% / {c.memoryMb}M
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {c.uptime}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <Button size="sm" variant="ghost" onClick={() => setLogContainer(c)}>
                          <ScrollText className="h-3.5 w-3.5" />
                          Logs
                        </Button>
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

      <Dialog open={Boolean(logContainer)} onOpenChange={(o) => !o && setLogContainer(null)}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle className="font-mono">{logContainer?.name} — Logs</DialogTitle>
            <DialogDescription>Simulated read-only container log output. No shell access.</DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border border-border bg-[#070709] p-3.5 font-mono text-xs text-zinc-300 space-y-1.5 max-h-72 overflow-auto">
            {logContainer?.logs.map((line, i) => (
              <div key={i} className="whitespace-nowrap">
                {line}
              </div>
            ))}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
