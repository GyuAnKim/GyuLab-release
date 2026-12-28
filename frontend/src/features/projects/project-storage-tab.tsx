import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Archive,
  Download,
  HardDrive,
  Info,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { API_BASE, request } from '@/api/http'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { formatBytes, formatRelativeTime } from '@/lib/utils'
import type { Project } from '@/types/domain'

interface StorageBackup {
  id: string
  bytes: number
  createdAt: string
  reason: string
}

interface StorageState {
  enabled: boolean
  attached: boolean
  volume: string | null
  mountPath: string
  message: string
  backups: StorageBackup[]
}

const REASON_META: Record<string, { label: string; variant: 'info' | 'default' | 'warning' | 'outline' }> = {
  activation: { label: 'Activation', variant: 'info' },
  manual: { label: 'Manual', variant: 'default' },
  'before-restore': { label: 'Before restore', variant: 'warning' },
  'pre-deploy': { label: 'Pre-deploy', variant: 'outline' },
  daily: { label: 'Daily', variant: 'outline' },
}

export function ProjectStorageTab({ project }: { project: Project }) {
  const qc = useQueryClient()
  const base = `/projects/${encodeURIComponent(project.id)}/storage`
  const key = ['project-storage', project.id]
  const [confirmation, setConfirmation] = useState<{ action: 'enable' | 'restore' | 'delete_backup'; backupId?: string } | null>(null)
  const query = useQuery({ queryKey: key, queryFn: () => request<StorageState>(base), throwOnError: false })
  const mutation = useMutation({
    mutationFn: (input: { action: 'enable' | 'backup' | 'restore' | 'delete_backup'; backupId?: string }) =>
      request<StorageState>(
        input.action === 'delete_backup'
          ? `${base}/backups/${encodeURIComponent(input.backupId ?? '')}`
          : `${base}/${input.action}`,
        {
          method: input.action === 'delete_backup' ? 'DELETE' : 'POST',
          body: JSON.stringify({
            confirmName: project.name,
            ...(input.action === 'restore' && input.backupId ? { backupId: input.backupId } : {}),
          }),
        },
      ),
    onSuccess: (data) => {
      qc.setQueryData(key, data)
      setConfirmation(null)
      toast.success(data.message)
    },
    onError: (e: Error) => {
      toast.error(e.message)
      void qc.invalidateQueries({ queryKey: key })
    },
  })

  if (query.isPending) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading persistent storage…">
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-40" />
            <Skeleton className="h-6 w-28" />
          </CardHeader>
          <CardContent className="space-y-4">
            <Skeleton className="h-4 w-3/4" />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-32" />
          </CardHeader>
          <CardContent>
            <Skeleton className="h-16 w-full" />
          </CardContent>
        </Card>
      </div>
    )
  }

  if (query.isError) {
    return (
      <Card role="alert">
        <CardContent className="flex flex-col items-center justify-center gap-3 py-10 text-center">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-status-danger/30 bg-status-danger/10 text-status-danger">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <div className="space-y-1">
            <p className="text-sm font-medium text-foreground">Unable to load persistent storage</p>
            <p className="text-xs text-muted-foreground">{query.error.message}</p>
          </div>
          <Button size="sm" variant="outline" onClick={() => void query.refetch()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </Button>
        </CardContent>
      </Card>
    )
  }

  const data = query.data
  const isHealthy = data.enabled && data.attached
  const statusLabel = data.enabled
    ? data.attached
      ? `Enabled · attached at ${data.mountPath || '/data'}`
      : data.message
    : data.message.includes('recovery')
      ? data.message
      : 'Not enabled'
  const statusVariant = isHealthy
    ? 'healthy'
    : data.enabled || data.message.includes('recovery')
      ? 'warning'
      : 'outline'

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex flex-wrap items-center gap-2.5">
            <CardTitle className="flex items-center gap-2">
              <HardDrive className="h-4 w-4 text-primary" />
              Persistent Storage
            </CardTitle>
            <Badge role="status" variant={statusVariant}>
              {isHealthy && <span className="h-1.5 w-1.5 rounded-full bg-status-healthy" aria-hidden="true" />}
              {statusLabel}
            </Badge>
          </div>
          <div className="flex items-center gap-2">
            {!data.enabled ? (
              <Button size="sm" disabled={mutation.isPending} onClick={() => setConfirmation({ action: 'enable' })}>
                {mutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <HardDrive className="h-3.5 w-3.5" />}
                Enable /data storage
              </Button>
            ) : (
              <Button
                size="sm"
                disabled={mutation.isPending || !data.attached}
                onClick={() => mutation.mutate({ action: 'backup' })}
              >
                {mutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                {mutation.isPending ? 'Working…' : 'Create backup'}
              </Button>
            )}
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          <p className="text-sm leading-relaxed text-muted-foreground">
            Keep content and uploads in{' '}
            <code className="whitespace-nowrap rounded bg-secondary px-1.5 py-0.5 font-mono text-xs text-foreground">
              {data.mountPath || '/data'}
            </code>{' '}
            across Git deployments and code rollbacks. The default internal app receives{' '}
            <code className="whitespace-nowrap rounded bg-secondary px-1.5 py-0.5 font-mono text-xs text-foreground">
              DATA_DIR={data.mountPath || '/data'}
            </code>
            .
          </p>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-border/80 bg-secondary/25 px-3.5 py-2.5">
              <p className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Mount path</p>
              <p className="mt-1 font-mono text-xs font-medium text-foreground">{data.mountPath || '/data'}</p>
            </div>
            <div className="rounded-lg border border-border/80 bg-secondary/25 px-3.5 py-2.5">
              <p className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Docker volume</p>
              <p className="mt-1 truncate font-mono text-xs font-medium text-foreground" title={data.volume ?? 'Not attached'}>
                {data.volume ?? 'Not attached'}
              </p>
            </div>
            <div className="rounded-lg border border-border/80 bg-secondary/25 px-3.5 py-2.5">
              <p className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Snapshot limit</p>
              <p className="mt-1 text-xs font-medium text-foreground">512 MiB · 20,000 entries</p>
            </div>
          </div>

          <div className="flex items-start gap-2.5 rounded-lg border border-border/70 bg-background/50 px-3.5 py-3 text-xs leading-relaxed text-muted-foreground">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            <div className="space-y-1">
              <p>
                Existing <code className="font-mono text-foreground/80">/data</code> files are migrated when enabled.
                Applications must read and write this path; files edited elsewhere are not migrated automatically.
              </p>
              <p>
                Activation and restore briefly stop the app. Backups briefly pause writes, run automatically before Git
                deploys, and daily backups require the server timer. Download a copy to protect against server disk loss.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex items-center gap-2">
            <CardTitle className="flex items-center gap-2">
              <Archive className="h-4 w-4 text-primary" />
              Data Backups
            </CardTitle>
            <Badge variant="outline">{data.backups.length}</Badge>
          </div>
          <Button
            size="sm"
            variant="ghost"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${query.isFetching ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </CardHeader>

        <CardContent>
          {data.backups.length === 0 ? (
            <EmptyState
              icon={<Archive className="h-5 w-5" />}
              title="No persistent data backups yet."
              description="Create a manual backup at any time, or enable storage to capture an initial snapshot."
            />
          ) : (
            <div className="divide-y divide-border rounded-lg border border-border bg-background/40">
              {data.backups.map((backup) => {
                const meta = REASON_META[backup.reason] ?? { label: backup.reason, variant: 'outline' as const }
                const canDelete = backup.reason === 'manual' || backup.reason === 'before-restore'
                return (
                  <div
                    key={backup.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-secondary/20"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <Badge variant={meta.variant}>{meta.label}</Badge>
                        <span className="font-medium text-foreground">{formatRelativeTime(backup.createdAt)}</span>
                        <span className="text-muted-foreground/60">·</span>
                        <span className="text-muted-foreground">{formatBytes(backup.bytes)}</span>
                        {backup.reason === 'activation' && (
                          <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                            <ShieldCheck className="h-3 w-3 text-status-info" />
                            Protected
                          </span>
                        )}
                      </div>
                      <p className="truncate font-mono text-xs text-muted-foreground">{backup.id}</p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <Button size="sm" variant="outline" asChild>
                        <a href={`${API_BASE}${base}/backups/${encodeURIComponent(backup.id)}/download`}>
                          <Download className="h-3.5 w-3.5" />
                          Download
                        </a>
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={mutation.isPending || !data.attached}
                        onClick={() => setConfirmation({ action: 'restore', backupId: backup.id })}
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        Restore
                      </Button>
                      {canDelete && (
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={mutation.isPending}
                          onClick={() => setConfirmation({ action: 'delete_backup', backupId: backup.id })}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete
                        </Button>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </CardContent>
      </Card>

      <ConfirmActionDialog
        open={confirmation !== null}
        onOpenChange={(open) => {
          if (!open && !mutation.isPending) setConfirmation(null)
        }}
        title={
          confirmation?.action === 'delete_backup'
            ? 'Delete data backup'
            : confirmation?.action === 'restore'
              ? 'Restore persistent data'
              : 'Enable persistent storage'
        }
        targetResource={confirmation?.action === 'delete_backup' ? confirmation.backupId ?? '' : project.name}
        confirmPhrase={project.name}
        isPending={mutation.isPending}
        impactDescription={
          confirmation?.action === 'delete_backup'
            ? 'Permanently delete this backup. The current /data files and other backups stay available.'
            : confirmation?.action === 'restore'
              ? 'Replace /data with this backup. A safety backup is created first. The app briefly stops; its code version stays the same.'
              : 'Migrate existing /data into an external Docker volume and restart the app. Files outside /data are unaffected.'
        }
        confirmLabel={
          confirmation?.action === 'delete_backup'
            ? 'Delete backup'
            : confirmation?.action === 'restore'
              ? 'Restore data'
              : 'Enable storage'
        }
        onConfirm={() => {
          if (confirmation) mutation.mutate(confirmation)
        }}
      />
    </div>
  )
}
