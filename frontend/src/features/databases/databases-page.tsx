import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  Archive,
  Database,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Link2,
  Loader2,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  Unlink2,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { PermissionGuard, usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { Input, SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import {
  DatabaseCredentialsDialog,
  type DatabaseCredentialTarget,
} from '@/features/databases/database-credentials-dialog'
import { DB_ADMIN_TOOLS } from '@/lib/db-admin-links'
import { formatRelativeTime } from '@/lib/utils'
import type { DatabaseEngine } from '@/types/domain'
import type { ManagedDatabase } from '@/types/resources'

export function DatabasesPage() {
  const qc = useQueryClient()
  const canManage = usePermission('databases:manage')
  const canViewCreds = usePermission('databases:credentials:view')

  const { data: databases = [], isLoading } = useQuery({
    queryKey: ['databases'],
    queryFn: resourcesApi.listDatabases,
  })

  const [query, setQuery] = useState('')
  const [engineFilter, setEngineFilter] = useState<'all' | DatabaseEngine>('all')
  const [statusView, setStatusView] = useState<'active' | 'deleted'>('active')
  const [createOpen, setCreateOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ManagedDatabase | null>(null)
  const [resetTarget, setResetTarget] = useState<ManagedDatabase | null>(null)
  const [credTarget, setCredTarget] = useState<DatabaseCredentialTarget | null>(null)

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['databases'] })
    void qc.invalidateQueries({ queryKey: ['projects'] })
    void qc.invalidateQueries({ queryKey: ['backups'] })
    void qc.invalidateQueries({ queryKey: ['overview'] })
  }

  const attachMutation = useMutation({
    mutationFn: ({ id, attach }: { id: string; attach: boolean }) =>
      resourcesApi.setDatabaseAttached(id, attach),
    onSuccess: (db) => {
      invalidate()
      toast.success(`${db.projectName}/${db.engine} ${db.attached ? 'attached' : 'detached'}`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const testMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.testDatabaseConnection(id),
    onSuccess: (res) => {
      if (res.ok) toast.success(`${res.message} · ${res.latencyMs}ms`)
      else toast.warning(res.message)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const backupMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.backupDatabase(id),
    onSuccess: (bkp) => {
      invalidate()
      toast.success(`Verified backup ${bkp.id} created`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const resetMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.resetDatabasePassword(id),
    onSuccess: (res) => {
      invalidate()
      toast.success(res.message)
      setResetTarget(null)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deleteMutation = useMutation({
    mutationFn: ({ id, confirmPhrase }: { id: string; confirmPhrase: string }) =>
      resourcesApi.deleteDatabase(id, confirmPhrase),
    onSuccess: (db) => {
      invalidate()
      toast.success(`Soft-deleted ${db.projectName}/${db.engine} (recoverable)`)
      setDeleteTarget(null)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const recoverMutation = useMutation({
    mutationFn: ({ id, confirmPhrase }: { id: string; confirmPhrase: string }) => resourcesApi.recoverDatabase(id, confirmPhrase),
    onSuccess: (db) => {
      invalidate()
      toast.success(`Recovered ${db.projectName}/${db.engine} in detached state`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return databases.filter((db) => {
      if (statusView === 'active' && db.status === 'deleted') return false
      if (statusView === 'deleted' && db.status !== 'deleted') return false
      if (engineFilter !== 'all' && db.engine !== engineFilter) return false
      if (!q) return true
      return (
        db.projectName.toLowerCase().includes(q) ||
        db.databaseName.toLowerCase().includes(q) ||
        db.engine.toLowerCase().includes(q) ||
        db.networkName.toLowerCase().includes(q)
      )
    })
  }, [databases, query, engineFilter, statusView])

  const pagination = usePagination(filtered, 4)

  const activeCount = databases.filter((d) => d.status === 'active').length
  const detachedCount = databases.filter((d) => d.status === 'detached').length
  const deletedCount = databases.filter((d) => d.status === 'deleted').length

  return (
    <div className="space-y-5">
      <PageHeader
        title="Databases"
        description="Managed PostgreSQL, MySQL, and MongoDB instances with isolated per-project Docker bridges."
        actions={
          <PermissionGuard permission="databases:manage">
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4" />
              New Database
            </Button>
          </PermissionGuard>
        }
      />

      {/* Summary Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card className="p-4">
          <p className="text-xs text-muted-foreground">Active Bridges</p>
          <p className="mt-1.5 text-2xl font-semibold tabular-nums text-status-healthy">{activeCount}</p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-muted-foreground">Detached</p>
          <p className="mt-1.5 text-2xl font-semibold tabular-nums text-status-warning">{detachedCount}</p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-muted-foreground">Recoverable (Deleted)</p>
          <p className="mt-1.5 text-2xl font-semibold tabular-nums text-muted-foreground">{deletedCount}</p>
        </Card>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <SearchInput
            value={query}
            onChange={(v) => {
              setQuery(v)
              pagination.setPage(1)
            }}
            placeholder="Search databases or networks..."
          />
          <Select
            aria-label="Filter by engine"
            value={engineFilter}
            onChange={(e) => {
              setEngineFilter(e.target.value as 'all' | DatabaseEngine)
              pagination.setPage(1)
            }}
          >
            <option value="all">All engines</option>
            <option value="postgres">PostgreSQL</option>
            <option value="mysql">MySQL</option>
            <option value="mongodb">MongoDB</option>
          </Select>
        </div>

        <div className="inline-flex items-center rounded-lg border border-border bg-surface p-0.5 text-xs">
          <button
            type="button"
            onClick={() => {
              setStatusView('active')
              pagination.setPage(1)
            }}
            className={`rounded-md px-3 py-1.5 font-medium transition-colors cursor-pointer ${
              statusView === 'active'
                ? 'bg-primary text-primary-foreground'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Active ({activeCount + detachedCount})
          </button>
          <button
            type="button"
            onClick={() => {
              setStatusView('deleted')
              pagination.setPage(1)
            }}
            className={`rounded-md px-3 py-1.5 font-medium transition-colors cursor-pointer ${
              statusView === 'deleted'
                ? 'bg-primary text-primary-foreground'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Deleted ({deletedCount})
          </button>
        </div>
      </div>

      {isLoading ? (
        <div className="space-y-3">
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Database className="h-5 w-5" />}
          title="No databases found"
          description="Try clearing filters or provision a new simulated database."
        />
      ) : (
        <div className="space-y-3.5">
          {pagination.pageItems.map((db) => (
            <Card key={db.id}>
              <CardContent className="space-y-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5 min-w-0">
                    <div className="flex flex-wrap items-center gap-2.5">
                      <Database className="h-4 w-4 text-status-info shrink-0" />
                      <span className="font-mono text-base font-semibold text-foreground">
                        {db.projectName} / {db.engine}
                      </span>
                      <Badge variant="outline" className="font-mono">
                        {db.engine} {db.version}
                      </Badge>
                      <StatusIndicator status={db.status} />
                      {db.backupVerified && <Badge variant="healthy">Backup verified</Badge>}
                    </div>
                    <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-muted-foreground">
                      <span>db: {db.databaseName}</span>
                      <span>host: {db.host}:{db.port}</span>
                      <span>bridge: {db.networkName}</span>
                      <span>sessions: {db.activeSessions}</span>
                      <span>size: {db.sizeMb} MB</span>
                      {db.lastBackupAt && <span>backup: {formatRelativeTime(db.lastBackupAt)}</span>}
                    </div>
                  </div>

                  {canManage && (
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      {db.status === 'deleted' ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={recoverMutation.isPending}
                          onClick={() => { const phrase = window.prompt(`Type ${db.projectName}/${db.engine} to recover`); if (phrase === `${db.projectName}/${db.engine}`) recoverMutation.mutate({ id: db.id, confirmPhrase: phrase }) }}
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Recover Deleted
                        </Button>
                      ) : (
                        <>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={attachMutation.isPending}
                            onClick={() => attachMutation.mutate({ id: db.id, attach: !db.attached })}
                          >
                            {db.attached ? <Unlink2 className="h-3.5 w-3.5" /> : <Link2 className="h-3.5 w-3.5" />}
                            {db.attached ? 'Detach' : 'Attach'}
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={testMutation.isPending}
                            onClick={() => testMutation.mutate(db.id)}
                          >
                            <Activity className="h-3.5 w-3.5" />
                            Test
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={backupMutation.isPending}
                            onClick={() => backupMutation.mutate(db.id)}
                          >
                            <Archive className="h-3.5 w-3.5" />
                            Backup
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setResetTarget(db)}
                          >
                            <KeyRound className="h-3.5 w-3.5" />
                            Reset Password
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            onClick={() => setDeleteTarget(db)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Delete
                          </Button>
                        </>
                      )}
                    </div>
                  )}
                </div>

                {canViewCreds && (
                  <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-border bg-surface px-3.5 py-2.5 text-xs">
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono min-w-0">
                      <span>
                        <span className="text-muted-foreground">{db.envPrefix}USERNAME: </span>
                        <span className="text-foreground">{db.maskedUsername}</span>
                      </span>
                      <span>
                        <span className="text-muted-foreground">{db.envPrefix}PASSWORD: </span>
                        <span className="text-foreground">{db.maskedPassword}</span>
                      </span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <Button size="sm" variant="outline" asChild>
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
                        onClick={() =>
                          setCredTarget({
                                  databaseId: db.id,
                            projectName: db.projectName,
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
                        <KeyRound className="h-3.5 w-3.5" />
                        Reveal
                      </Button>
                    </div>
                  </div>
                )}

                {db.status === 'deleted' && db.deletionId && (
                  <p className="text-xs font-mono text-muted-foreground">
                    Deletion ID: {db.deletionId} · Soft-deleted {db.deletedAt ? formatRelativeTime(db.deletedAt) : ''} — recoverable via Phase 9 recover-deleted workflow.
                  </p>
                )}
              </CardContent>
            </Card>
          ))}

          <PaginationBar
            page={pagination.page}
            totalPages={pagination.totalPages}
            totalItems={pagination.totalItems}
            startIndex={pagination.startIndex}
            endIndex={pagination.endIndex}
            pageSize={pagination.pageSize}
            pageSizeOptions={[4, 8, 16]}
            onPageChange={pagination.setPage}
            onPageSizeChange={pagination.setPageSize}
          />
        </div>
      )}

      <CreateDatabaseDialog open={createOpen} onOpenChange={setCreateOpen} onCreated={invalidate} />

      <DatabaseCredentialsDialog
        open={Boolean(credTarget)}
        onOpenChange={(o) => !o && setCredTarget(null)}
        target={credTarget}
      />

      <ConfirmActionDialog
        open={Boolean(resetTarget)}
        onOpenChange={(o) => !o && setResetTarget(null)}
        title="Reset Database Password"
        targetResource={resetTarget ? `${resetTarget.projectName}/${resetTarget.engine}` : ''}
        impactDescription="Rotates the scoped database account credential and requires re-attaching the project bridge to inject the updated env file."
        backupStatus={resetTarget?.backupVerified ? 'Verified backup available' : 'No verified backup'}
        safetyChecks={[
          { label: 'Database bridge detached before password rotation', passed: resetTarget ? !resetTarget.attached : false },
          { label: 'Administrator confirmation required', passed: true },
        ]}
        variant="warning"
        confirmLabel="Rotate Password (Simulated)"
        isPending={resetMutation.isPending}
        onConfirm={async () => {
          if (resetTarget) await resetMutation.mutateAsync(resetTarget.id)
        }}
      />

      <ConfirmActionDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(o) => !o && setDeleteTarget(null)}
        title="Delete Managed Database"
        targetResource={deleteTarget ? `${deleteTarget.projectName}/${deleteTarget.engine}` : ''}
        impactDescription="Creates and verifies a recovery backup before removing the database and its scoped account. The recovery record remains available."
        backupStatus="Automatically created and verified before deletion"
        backupStatusVariant="outline"
        safetyChecks={[
          { label: 'Database bridge detached and ready', passed: deleteTarget ? !deleteTarget.attached && deleteTarget.status === 'detached' : false },
          { label: 'Zero active database sessions', passed: deleteTarget ? deleteTarget.activeSessions === 0 : false },
        ]}
        confirmPhrase={deleteTarget ? `${deleteTarget.projectName}/${deleteTarget.engine}` : ''}
        confirmLabel="Delete Database"
        isPending={deleteMutation.isPending}
        onConfirm={async () => {
          if (deleteTarget) {
            await deleteMutation.mutateAsync({
              id: deleteTarget.id,
              confirmPhrase: `${deleteTarget.projectName}/${deleteTarget.engine}`,
            })
          }
        }}
      />
    </div>
  )
}

function generateDbPassword() {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%'
  let out = ''
  for (let i = 0; i < 20; i++) {
    out += chars[Math.floor(Math.random() * chars.length)]
  }
  return out
}

function CreateDatabaseDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: () => void
}) {
  const [projectName, setProjectName] = useState('myproject')
  const [engine, setEngine] = useState<DatabaseEngine>('postgres')
  const [databaseName, setDatabaseName] = useState('')
  const [attachImmediately, setAttachImmediately] = useState(true)
  const [autoPassword, setAutoPassword] = useState(true)
  const [customPassword, setCustomPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)

  const passwordMismatch = !autoPassword && Boolean(confirmPassword) && customPassword !== confirmPassword
  const customTooShort = !autoPassword && Boolean(customPassword) && customPassword.length < 8
  const canSubmit = autoPassword || (customPassword.length >= 8 && customPassword === confirmPassword)

  const resetForm = () => {
    setDatabaseName('')
    setCustomPassword('')
    setConfirmPassword('')
    setShowPassword(false)
    setAutoPassword(true)
  }

  const createMutation = useMutation({
    mutationFn: () =>
      resourcesApi.createDatabase({
        projectName,
        engine,
        databaseName: '',
        attachImmediately,
      }),
    onSuccess: (db) => {
      onCreated()
      toast.success(
        `Provisioned ${db.projectName}/${db.engine} with ${autoPassword ? 'auto-generated' : 'custom'} password`,
      )
      resetForm()
      onOpenChange(false)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) resetForm()
        onOpenChange(next)
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Create Database (Simulated)</DialogTitle>
          <DialogDescription>
            Register an isolated database schema on a shared engine. Password is never saved in browser storage.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3.5 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            if (!canSubmit) return
            createMutation.mutate()
          }}
        >
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label htmlFor="db-project" className="text-xs font-medium text-muted-foreground">
                Project
              </label>
              <Select
                id="db-project"
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                className="w-full"
              >
                {['myproject', 'demo', 'autoproject', 'newproject', 'delete-test'].map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="db-engine" className="text-xs font-medium text-muted-foreground">
                Engine
              </label>
              <Select
                id="db-engine"
                value={engine}
                onChange={(e) => setEngine(e.target.value as DatabaseEngine)}
                className="w-full"
              >
                <option value="postgres">PostgreSQL 16</option>
                <option value="mysql">MySQL 8.4</option>
                <option value="mongodb">MongoDB 7.0</option>
              </Select>
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="db-name" className="text-xs font-medium text-muted-foreground">
              Database name
            </label>
            <Input
              id="db-name"
              value={databaseName}
              disabled
              onChange={(e) => setDatabaseName(e.target.value.replace(/[^a-zA-Z0-9_]/g, ''))}
              placeholder={`${projectName}_${engine}_db`}
              className="font-mono"
            />
            <p className="text-xs text-muted-foreground">
              3 to 63 characters: letters, numbers, and underscores.
            </p>
          </div>

          <div className="rounded-lg border border-border bg-surface p-3.5 space-y-2.5">
            <label className="flex items-center gap-2 cursor-pointer text-xs font-medium text-foreground">
              <input
                type="checkbox"
                checked={autoPassword}
                disabled onChange={() => setAutoPassword(true)}
              />
              <span>Auto-generate strong password (recommended)</span>
            </label>

            {autoPassword ? (
              <p className="text-xs text-muted-foreground leading-relaxed">
                Matches Phase 9 policy: backend generates a strong credential, stores it in a root-only env file, and injects <span className="font-mono text-foreground">GYULAB_*</span> into the app container.
              </p>
            ) : (
              <div className="space-y-3 pt-1">
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label htmlFor="db-pass" className="text-xs font-medium text-muted-foreground">
                      Password
                    </label>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-6 px-2 text-xs text-primary"
                      onClick={() => {
                        const pw = generateDbPassword()
                        setCustomPassword(pw)
                        setConfirmPassword(pw)
                        setShowPassword(true)
                      }}
                    >
                      <Sparkles className="h-3 w-3" />
                      Generate
                    </Button>
                  </div>
                  <div className="relative">
                    <Input
                      id="db-pass"
                      type={showPassword ? 'text' : 'password'}
                      value={customPassword}
                      onChange={(e) => setCustomPassword(e.target.value)}
                      placeholder="Enter at least 8 characters"
                      className="pr-9 font-mono"
                      autoComplete="new-password"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((v) => !v)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground cursor-pointer"
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                    >
                      {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                    </button>
                  </div>
                  {customTooShort && (
                    <p className="text-xs text-status-danger">Password must be at least 8 characters.</p>
                  )}
                </div>

                <div className="space-y-1.5">
                  <label htmlFor="db-pass-confirm" className="text-xs font-medium text-muted-foreground">
                    Confirm password
                  </label>
                  <Input
                    id="db-pass-confirm"
                    type={showPassword ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-enter the password"
                    className="font-mono"
                    autoComplete="new-password"
                  />
                  {passwordMismatch && (
                    <p className="text-xs text-status-danger">Passwords do not match.</p>
                  )}
                </div>
              </div>
            )}
          </div>

          <label className="flex items-center gap-2 text-xs text-foreground cursor-pointer">
            <input
              type="checkbox"
              checked={attachImmediately}
              onChange={(e) => setAttachImmediately(e.target.checked)}
              className="rounded border-input"
            />
            Attach isolated Docker bridge immediately
          </label>

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!canSubmit || createMutation.isPending}>
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Create Database
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
