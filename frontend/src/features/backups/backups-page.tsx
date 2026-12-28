import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, CheckCircle2, Loader2, RotateCcw, ShieldCheck, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/feedback'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { formatBytes, formatDuration, formatRelativeTime } from '@/lib/utils'
import type { BackupRecord } from '@/types/domain'

export function BackupsPage() {
  const qc = useQueryClient()
  const canManage = usePermission('backups:manage')
  const { data: backups = [], isLoading } = useQuery({
    queryKey: ['backups'],
    queryFn: resourcesApi.listBackups,
  })
  const { data: recoveryHistory = [] } = useQuery({
    queryKey: ['recovery-history'],
    queryFn: resourcesApi.listRecoveryHistory,
  })

  const [restoreTarget, setRestoreTarget] = useState<BackupRecord | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<BackupRecord | null>(null)
  const [deleteConfirm, setDeleteConfirm] = useState('')
  const [deletePassword, setDeletePassword] = useState('')
  const [filterType, setFilterType] = useState<'all' | 'database' | 'project'>('all')

  const verifyMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.verifyBackup(id),
    onSuccess: (bkp) => {
      void qc.invalidateQueries({ queryKey: ['backups'] })
      toast.success(`Checksum verified for ${bkp.id}`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const restoreMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.simulateRestore(id),
    onSuccess: (rec) => {
      void qc.invalidateQueries({ queryKey: ['recovery-history'] })
      toast.success(`Simulated restore ${rec.outcome} for ${rec.targetName}`)
      setRestoreTarget(null)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deleteMutation = useMutation({
    mutationFn: () => {
      if (!deleteTarget) throw new Error('No backup selected')
      return resourcesApi.deleteBackups({
        ids: [deleteTarget.id],
        password: deletePassword,
        confirmation: deleteConfirm.trim(),
        permanentConfirmation: 'PERMANENT DELETE',
        earlyConfirmation: 'DELETE UNEXPIRED BACKUPS',
        pinnedConfirmation: 'DELETE PINNED BACKUPS',
      })
    },
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['backups'] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      if (res.failed > 0) {
        toast.warning('Backup deletion partially failed; check server logs before retrying.')
      } else {
        toast.success(`Permanently deleted backup ${deleteTarget?.id ?? ''}`)
      }
      setDeleteTarget(null)
      setDeleteConfirm('')
      setDeletePassword('')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const visibleBackups = backups.filter((b) => filterType === 'all' || b.targetType === filterType)
  const pagination = usePagination(visibleBackups, 5)

  return (
    <div className="space-y-5">
      <PageHeader
        title="Backups & Recovery"
        description="Verified project and database backups, SHA-256 integrity checks, and isolated restore testing."
        actions={
          <Select
            aria-label="Filter backup target type"
            value={filterType}
            onChange={(e) => {
              setFilterType(e.target.value as 'all' | 'database' | 'project')
              pagination.setPage(1)
            }}
          >
            <option value="all">All targets</option>
            <option value="database">Database backups</option>
            <option value="project">Project backups</option>
          </Select>
        }
      />

      <div className="space-y-3">
        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Archive className="h-4 w-4 text-muted-foreground" />
              Backup Records
            </CardTitle>
            <Badge variant="outline" className="font-mono">
              {visibleBackups.length} archives
            </Badge>
          </CardHeader>
          {isLoading ? (
            <CardContent>
              <Skeleton className="h-44 w-full" />
            </CardContent>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Target</th>
                    <th className="px-4 py-3">Type</th>
                    <th className="px-4 py-3">Size</th>
                    <th className="px-4 py-3">SHA-256</th>
                    <th className="px-4 py-3">Integrity</th>
                    <th className="px-4 py-3">Created</th>
                    {canManage && <th className="px-4 py-3 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((bkp) => (
                    <tr key={bkp.id} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3">
                        <p className="font-mono font-medium text-foreground">{bkp.targetName}</p>
                        <p className="font-mono text-xs text-muted-foreground">{bkp.id}</p>
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant="default">{bkp.engine ?? bkp.targetType}</Badge>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs tabular-nums text-muted-foreground whitespace-nowrap">
                        {formatBytes(bkp.sizeBytes)}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                        {bkp.checksumSha256.slice(0, 12)}…
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant={bkp.verified ? 'healthy' : 'warning'}>
                          <CheckCircle2 className="h-3 w-3" />
                          {bkp.verified ? 'Verified' : 'Pending'}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {formatRelativeTime(bkp.createdAt)}
                      </td>
                      {canManage && (
                        <td className="px-4 py-3 text-right whitespace-nowrap space-x-1.5">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={verifyMutation.isPending}
                            onClick={() => verifyMutation.mutate(bkp.id)}
                          >
                            <ShieldCheck className="h-3.5 w-3.5" />
                            Verify
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setRestoreTarget(bkp)}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                            Test Restore
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setDeleteTarget(bkp)
                              setDeleteConfirm('')
                              setDeletePassword('')
                            }}
                          >
                            <Trash2 className="h-3.5 w-3.5 text-status-danger" />
                            Delete
                          </Button>
                        </td>
                      )}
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
          pageSizeOptions={[5, 10, 20]}
          onPageChange={pagination.setPage}
          onPageSizeChange={pagination.setPageSize}
        />
      </div>

      <Card className="overflow-hidden">
        <CardHeader className="flex-wrap">
          <CardTitle>Recovery &amp; Restore History</CardTitle>
          <Badge variant="outline" className="font-mono">
            restore-history
          </Badge>
        </CardHeader>
        <div className="divide-y divide-border">
          {recoveryHistory.map((rec) => (
            <div key={rec.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-sm">
              <div className="space-y-0.5 min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-mono font-medium text-foreground">{rec.targetName}</span>
                  <span className="font-mono text-xs text-muted-foreground">({rec.backupId})</span>
                </div>
                <p className="text-xs text-muted-foreground">{rec.details}</p>
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <span className="font-mono text-xs text-muted-foreground">
                  {formatDuration(rec.durationSeconds)} · {formatRelativeTime(rec.timestamp)}
                </span>
                <Badge
                  variant={
                    rec.outcome === 'completed'
                      ? 'healthy'
                      : rec.outcome === 'compensated'
                        ? 'warning'
                        : 'danger'
                  }
                >
                  {rec.outcome}
                </Badge>
              </div>
            </div>
          ))}
        </div>
      </Card>

      <ConfirmActionDialog
        open={Boolean(restoreTarget)}
        onOpenChange={(o) => !o && setRestoreTarget(null)}
        title="Simulate Backup Restore"
        targetResource={restoreTarget ? `${restoreTarget.targetName} (${restoreTarget.id})` : ''}
        impactDescription="Validates the selected archive inside an isolated temporary container and compares data fingerprints without modifying live data."
        backupStatus={restoreTarget?.verified ? 'SHA-256 checksum verified' : 'Verification pending'}
        confirmPhrase={
          restoreTarget?.engine && restoreTarget.projectName
            ? `${restoreTarget.projectName}/${restoreTarget.engine}`
            : restoreTarget?.projectName
        }
        variant="warning"
        confirmLabel="Run Restore Test (Simulated)"
        isPending={restoreMutation.isPending}
        onConfirm={async () => {
          if (restoreTarget) await restoreMutation.mutateAsync(restoreTarget.id)
        }}
      />

      <Dialog
        open={Boolean(deleteTarget)}
        onOpenChange={(o) => {
          if (!o) {
            setDeleteTarget(null)
            setDeleteConfirm('')
            setDeletePassword('')
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Permanently Delete Backup?</DialogTitle>
            <DialogDescription>
              This permanently removes the backup archive from server storage and cannot be undone.
            </DialogDescription>
          </DialogHeader>
          {deleteTarget && (
            <div className="space-y-3 text-xs">
              <div className="rounded-md border border-border bg-surface px-3 py-2.5 space-y-1 font-mono">
                <p className="text-foreground font-semibold">{deleteTarget.targetName}</p>
                <p className="text-muted-foreground break-all">{deleteTarget.id}</p>
                <p className="text-muted-foreground">
                  {deleteTarget.engine ?? deleteTarget.targetType} · {formatBytes(deleteTarget.sizeBytes)}
                </p>
              </div>
              <div className="space-y-1.5">
                <label className="block text-muted-foreground">
                  Type <code className="font-mono text-foreground">DELETE BACKUPS</code> to confirm
                </label>
                <Input
                  value={deleteConfirm}
                  onChange={(e) => setDeleteConfirm(e.target.value)}
                  placeholder="DELETE BACKUPS"
                  className="font-mono"
                />
              </div>
              <div className="space-y-1.5">
                <label className="block text-muted-foreground">Administrator Password</label>
                <Input
                  type="password"
                  value={deletePassword}
                  onChange={(e) => setDeletePassword(e.target.value)}
                  placeholder="Enter admin password"
                />
              </div>
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={
                deleteMutation.isPending ||
                deleteConfirm.trim() !== 'DELETE BACKUPS' ||
                !deletePassword
              }
              onClick={() => deleteMutation.mutate()}
            >
              {deleteMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Delete Permanently
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
