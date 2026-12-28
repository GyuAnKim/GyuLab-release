import { useQuery } from '@tanstack/react-query'
import { FileSearch } from 'lucide-react'
import { useMemo, useState } from 'react'
import { systemApi } from '@/api/system-client'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { formatTimestamp } from '@/lib/utils'

export function AuditLogsPage() {
  const [query, setQuery] = useState('')
  const [resultFilter, setResultFilter] = useState<'all' | 'success' | 'warning' | 'error'>('all')
  const { data: events = [], isLoading, isError, error } = useQuery({
    queryKey: ['audit-logs'],
    queryFn: systemApi.listAuditLogs,
  })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return events.filter((ev) => {
      if (resultFilter !== 'all' && ev.result !== resultFilter) return false
      if (!q) return true
      return (
        ev.action.toLowerCase().includes(q) ||
        ev.targetName.toLowerCase().includes(q) ||
        ev.actor.toLowerCase().includes(q) ||
        ev.details.toLowerCase().includes(q)
      )
    })
  }, [events, query, resultFilter])

  const pagination = usePagination(filtered, 6)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Audit Logs"
        description="Administrator-only trail of actions, target resources, actors, outcomes, and operation details."
        badge={
          <Badge variant="outline" className="font-mono">
            {filtered.length} events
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
          placeholder="Search action, target, actor..."
        />
        <Select
          aria-label="Filter by result"
          value={resultFilter}
          onChange={(e) => {
            setResultFilter(e.target.value as typeof resultFilter)
            pagination.setPage(1)
          }}
        >
          <option value="all">All results</option>
          <option value="success">Success</option>
          <option value="warning">Warning</option>
          <option value="error">Error</option>
        </Select>
      </div>

      {isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : isError ? (
        <Card>
          <CardContent className="p-6 text-center text-sm text-muted-foreground">
            Failed to load audit logs: {error instanceof Error ? error.message : 'Backend unavailable'}
          </CardContent>
        </Card>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<FileSearch className="h-5 w-5" />}
          title="No matching audit events"
          description="Connect the FastAPI backend or adjust your filters."
        />
      ) : (
        <div className="space-y-3">
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Timestamp</th>
                    <th className="px-4 py-3">Action</th>
                    <th className="px-4 py-3">Target</th>
                    <th className="px-4 py-3">Actor</th>
                    <th className="px-4 py-3">Result</th>
                    <th className="px-4 py-3">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((ev) => (
                    <tr key={ev.id} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {formatTimestamp(ev.timestamp)}
                      </td>
                      <td className="px-4 py-3 font-mono font-medium text-foreground whitespace-nowrap">{ev.action}</td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">{ev.targetName}</td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">{ev.actor}</td>
                      <td className="px-4 py-3">
                        <Badge
                          variant={
                            ev.result === 'success'
                              ? 'healthy'
                              : ev.result === 'warning'
                                ? 'warning'
                                : 'danger'
                          }
                        >
                          {ev.result}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 text-muted-foreground min-w-[260px]">{ev.details}</td>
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
    </div>
  )
}
