import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Bell, Check, CheckCheck, Info } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { systemApi } from '@/api/system-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { PageHeader } from '@/components/ui/page-header'
import { Select } from '@/components/ui/select'
import { cn, formatRelativeTime } from '@/lib/utils'

export function NotificationsPage() {
  const qc = useQueryClient()
  const [filter, setFilter] = useState<'all' | 'open' | 'acknowledged'>('all')
  const { data: alerts = [], isLoading } = useQuery({
    queryKey: ['notifications'],
    queryFn: systemApi.listNotifications,
  })

  const ackMutation = useMutation({
    mutationFn: (id: string) => systemApi.acknowledgeNotification(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notifications'] })
      toast.success('Notification acknowledged')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const ackAllMutation = useMutation({
    mutationFn: systemApi.acknowledgeAllNotifications,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notifications'] })
      toast.success('All notifications marked acknowledged')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const filtered = alerts.filter((a) => {
    if (filter === 'open') return !a.acknowledged
    if (filter === 'acknowledged') return a.acknowledged
    return true
  })

  const openCount = alerts.filter((a) => !a.acknowledged).length

  return (
    <div className="space-y-5">
      <PageHeader
        title="Notifications"
        badge={openCount > 0 ? <Badge variant="warning" className="font-mono">{openCount} open</Badge> : undefined}
        description="System alerts, detached bridge warnings, CRL renewal reminders, and validation notices."
        actions={
          <>
            <Select
              aria-label="Filter notifications"
              value={filter}
              onChange={(e) => setFilter(e.target.value as typeof filter)}
            >
              <option value="all">All</option>
              <option value="open">Open</option>
              <option value="acknowledged">Acknowledged</option>
            </Select>
            {openCount > 0 && (
              <Button variant="outline" disabled={ackAllMutation.isPending} onClick={() => ackAllMutation.mutate()}>
                <CheckCheck className="h-4 w-4" />
                Mark all read
              </Button>
            )}
          </>
        }
      />

      {isLoading ? (
        <Skeleton className="h-44 w-full" />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Bell className="h-5 w-5" />}
          title="No notifications in this view"
          description="You are caught up on all alerts."
        />
      ) : (
        <div className="space-y-3">
          {filtered.map((alert) => (
            <Card
              key={alert.id}
              className={cn(
                alert.severity === 'warning' && !alert.acknowledged && 'border-status-warning/40 bg-status-warning/[0.03]',
              )}
            >
              <CardContent className="flex flex-wrap items-start justify-between gap-4">
                <div className="flex items-start gap-3 min-w-0 flex-1">
                  {alert.severity === 'warning' ? (
                    <AlertTriangle className="h-4 w-4 text-status-warning shrink-0 mt-0.5" />
                  ) : (
                    <Info className="h-4 w-4 text-status-info shrink-0 mt-0.5" />
                  )}
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-foreground">{alert.title}</span>
                      <Badge variant="outline" className="font-mono">
                        {alert.source}
                      </Badge>
                      {alert.acknowledged && <Badge variant="default">Acknowledged</Badge>}
                    </div>
                    <p className="text-sm text-muted-foreground leading-relaxed">{alert.message}</p>
                    <p className="font-mono text-xs text-muted-foreground">{formatRelativeTime(alert.timestamp)}</p>
                  </div>
                </div>
                {!alert.acknowledged && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={ackMutation.isPending}
                    onClick={() => ackMutation.mutate(alert.id)}
                  >
                    <Check className="h-3.5 w-3.5" />
                    Acknowledge
                  </Button>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  )
}
