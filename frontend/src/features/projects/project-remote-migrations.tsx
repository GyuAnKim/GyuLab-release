import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, KeyRound, Loader2, Lock, Play, Plug, Plus, Server, ShieldCheck, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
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
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatRelativeTime } from '@/lib/utils'
import type { DatabaseEngine, Project } from '@/types/domain'
import type { RemoteDbConnection, RemoteMigrationPlan } from '@/types/profiles'

export function ProjectRemoteMigrationsCard({ project }: { project: Project }) {
  const qc = useQueryClient()
  const [addOpen, setAddOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<RemoteDbConnection | null>(null)
  const [plan, setPlan] = useState<RemoteMigrationPlan | null>(null)
  const [testingId, setTestingId] = useState<string | null>(null)
  const [previewingId, setPreviewingId] = useState<string | null>(null)

  const { data: connections = [] } = useQuery({
    queryKey: ['remote-db-connections', project.name],
    queryFn: () => resourcesApi.listRemoteDbConnections(project.name),
  })
  const { data: history = [] } = useQuery({
    queryKey: ['remote-db-history', project.name],
    queryFn: () => resourcesApi.listRemoteDbHistory(project.name),
  })

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['remote-db-connections', project.name] })
    void qc.invalidateQueries({ queryKey: ['remote-db-history', project.name] })
  }

  const testMutation = useMutation({
    mutationFn: (connId: string) => resourcesApi.testRemoteDbConnection(project.name, connId),
    onMutate: (id) => setTestingId(id),
    onSuccess: (res) => {
      refresh()
      toast.success(
        res.connection.autoRecoverySupported
          ? `Connected to ${res.connection.name} (Auto-Recovery verified)`
          : `Connected to ${res.connection.name} (Backup/restore privileges not verified)`,
      )
    },
    onError: (e: Error) => {
      refresh()
      toast.error(e.message)
    },
    onSettled: () => setTestingId(null),
  })

  const previewMutation = useMutation({
    mutationFn: (connId: string) => resourcesApi.previewRemoteDbMigration(project.name, connId),
    onMutate: (id) => setPreviewingId(id),
    onSuccess: (res) => setPlan(res),
    onError: (e: Error) => toast.error(e.message),
    onSettled: () => setPreviewingId(null),
  })

  const deleteMutation = useMutation({
    mutationFn: (conn: RemoteDbConnection) => resourcesApi.deleteRemoteDbConnection(project.name, conn.id, conn.name),
    onSuccess: (res) => {
      refresh()
      setDeleteTarget(null)
      toast.success(res.message)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Card>
      <CardHeader className="flex-wrap">
        <div className="flex flex-wrap items-center gap-2">
          <Database className="h-4 w-4 text-primary" />
          <CardTitle>Remote Database Migrations</CardTitle>
          <Badge variant="outline" className="font-mono">{connections.length}</Badge>
        </div>
        <Button size="sm" onClick={() => setAddOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          Add DB Target
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {connections.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border bg-surface/50 px-5 py-7 text-center space-y-2.5">
            <div className="mx-auto flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-background text-muted-foreground">
              <Server className="h-4 w-4" />
            </div>
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">No remote database targets configured</p>
              <p className="mx-auto max-w-md text-xs text-muted-foreground">
                Connect an external PostgreSQL, MySQL, or MongoDB instance to review schema changes, run verified backups, and apply approved migrations.
              </p>
            </div>
            <div className="flex items-center justify-center gap-1.5 pt-0.5">
              <Badge variant="outline">PostgreSQL</Badge>
              <Badge variant="outline">MySQL</Badge>
              <Badge variant="outline">MongoDB</Badge>
            </div>
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {connections.map((conn) => (
              <div key={conn.id} className="rounded-lg border border-border bg-surface p-3.5 space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-semibold text-foreground">{conn.name}</span>
                      <Badge variant="info">{conn.engine}</Badge>
                      <Badge variant={conn.connectionStatus === 'connected' ? 'healthy' : conn.connectionStatus === 'error' ? 'danger' : 'outline'}>
                        {conn.connectionStatus}
                      </Badge>
                    </div>
                    <p className="mt-0.5 font-mono text-xs text-muted-foreground truncate">
                      {conn.username}@{conn.host}:{conn.port}/{conn.databaseName} ({conn.location})
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {conn.autoRecoverySupported ? (
                    <Badge variant="healthy">
                      <ShieldCheck className="h-3 w-3" />
                      Auto-Recovery Verified
                    </Badge>
                  ) : (
                    <Badge variant="warning">Auto-Recovery Unverified</Badge>
                  )}
                  <Badge variant="outline">TLS: {conn.tlsMode}</Badge>
                </div>

                {conn.lastCheckError && <p className="text-xs text-status-danger">{conn.lastCheckError}</p>}

                <div className="flex flex-wrap justify-end gap-1.5 border-t border-border pt-2">
                  <Button size="sm" variant="outline" disabled={testingId === conn.id} onClick={() => testMutation.mutate(conn.id)}>
                    {testingId === conn.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plug className="h-3.5 w-3.5" />}
                    Verify Privileges
                  </Button>
                  <Button size="sm" variant="secondary" disabled={previewingId === conn.id} onClick={() => previewMutation.mutate(conn.id)}>
                    {previewingId === conn.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                    Review &amp; Migrate
                  </Button>
                  <Button size="icon-sm" variant="destructive" aria-label={`Delete ${conn.name}`} onClick={() => setDeleteTarget(conn)}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}

        {history.length > 0 && (
          <div className="space-y-1.5 border-t border-border pt-3">
            <p className="text-xs font-medium text-muted-foreground">Recent Remote Migration History</p>
            {history.slice(0, 5).map((item) => (
              <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-foreground">{item.connectionName}</span>
                  <Badge variant={item.status === 'succeeded' ? 'healthy' : item.status === 'rolled_back' ? 'warning' : 'danger'}>
                    {item.status}
                  </Badge>
                  <span className="font-mono text-muted-foreground">{item.appliedIds.length} applied</span>
                  {item.recovered && <Badge variant="warning">Auto-Recovered</Badge>}
                </div>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {item.backupSha256 ? `bak:${item.backupSha256.slice(0, 10)} · ` : ''}{item.actor} · {formatRelativeTime(item.startedAt)}
                </span>
              </div>
            ))}
          </div>
        )}

        {addOpen && <AddRemoteDbDialog project={project} onClose={() => setAddOpen(false)} onCreated={refresh} />}
        {plan && <ApproveRemoteMigrationDialog project={project} plan={plan} onClose={() => setPlan(null)} onExecuted={refresh} />}
        {deleteTarget && (
          <ConfirmActionDialog
            open
            onOpenChange={(open) => !open && setDeleteTarget(null)}
            title="Remove Database Connection"
            targetResource={deleteTarget.name}
            impactDescription="Removes the saved remote database connection and encrypted password from GyuLab. The remote database is not modified."
            confirmPhrase={deleteTarget.name}
            confirmLabel="Remove Connection"
            isPending={deleteMutation.isPending}
            onConfirm={() => deleteMutation.mutateAsync(deleteTarget).then(() => undefined, () => undefined)}
          />
        )}
      </CardContent>
    </Card>
  )
}

function AddRemoteDbDialog({ project, onClose, onCreated }: { project: Project; onClose: () => void; onCreated: () => void }) {
  const managedDbs = project.databases.filter((db) => db.status !== 'deleted')
  const [location, setLocation] = useState<'remote' | 'local'>('remote')
  const [selectedManagedId, setSelectedManagedId] = useState<string>(managedDbs[0]?.databaseId ?? 'custom')
  const [name, setName] = useState('')
  const [engine, setEngine] = useState<DatabaseEngine>('postgres')
  const [host, setHost] = useState('')
  const [port, setPort] = useState('5432')
  const [databaseName, setDatabaseName] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [tlsMode, setTlsMode] = useState<'disable' | 'prefer' | 'require'>('require')

  const selectedManaged = location === 'local' ? managedDbs.find((d) => d.databaseId === selectedManagedId) ?? null : null
  const useManagedAuto = location === 'local' && Boolean(selectedManaged)

  const engineLabel = (eng: DatabaseEngine) =>
    eng === 'postgres' ? 'PostgreSQL' : eng === 'mysql' ? 'MySQL' : 'MongoDB'

  const switchLocation = (next: 'remote' | 'local') => {
    setLocation(next)
    if (next === 'local') {
      setTlsMode('disable')
      if (managedDbs.length > 0) {
        const first = managedDbs[0]
        setSelectedManagedId(first.databaseId)
        setEngine(first.engine)
        setPort(String(first.port))
        if (!name.trim()) setName(`Local ${engineLabel(first.engine)}`)
      } else {
        setSelectedManagedId('custom')
        setHost('127.0.0.1')
      }
    } else {
      setTlsMode('require')
      if (host === '127.0.0.1') setHost('')
    }
  }

  const pickManagedDb = (dbId: string) => {
    setSelectedManagedId(dbId)
    if (dbId === 'custom') {
      setHost('127.0.0.1')
      setTlsMode('disable')
      return
    }
    const found = managedDbs.find((d) => d.databaseId === dbId)
    if (found) {
      setEngine(found.engine)
      setPort(String(found.port))
      setName(`Local ${engineLabel(found.engine)}`)
    }
  }

  const create = useMutation({
    mutationFn: () =>
      useManagedAuto && selectedManaged
        ? resourcesApi.createRemoteDbConnection(project.name, {
            location: 'local',
            managedDatabaseId: selectedManaged.databaseId,
            name: name.trim() || `Local ${engineLabel(selectedManaged.engine)}`,
          })
        : resourcesApi.createRemoteDbConnection(project.name, {
            name: name.trim(),
            engine,
            location,
            host: host.trim(),
            port: Number(port) || undefined,
            databaseName: databaseName.trim(),
            username: username.trim(),
            password,
            tlsMode,
          }),
    onSuccess: (conn) => {
      onCreated()
      toast.success(`Added connection "${conn.name}"`)
      onClose()
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const engineOptions: { id: DatabaseEngine; label: string; defaultPort: string }[] = [
    { id: 'postgres', label: 'PostgreSQL', defaultPort: '5432' },
    { id: 'mysql', label: 'MySQL', defaultPort: '3306' },
    { id: 'mongodb', label: 'MongoDB', defaultPort: '27017' },
  ]

  const canSave = useManagedAuto
    ? Boolean(selectedManaged && (name.trim() || true)) && !create.isPending
    : Boolean(name.trim() && host.trim() && databaseName.trim() && username.trim()) && !create.isPending

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Database className="h-4 w-4 text-primary" />
            Add Database Target
          </DialogTitle>
          <DialogDescription>
            Connect an external database or auto-link a local GyuLab managed database for approved schema migrations.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {/* 1. Location Selector */}
          <div className="space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Target Location</p>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => switchLocation('remote')}
                className={`rounded-lg border px-3 py-2.5 text-left transition-colors cursor-pointer ${
                  location === 'remote'
                    ? 'border-primary bg-primary/10 text-foreground'
                    : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                }`}
              >
                <p className="text-xs font-semibold">Remote Server</p>
                <p className="text-[11px] opacity-75">External cloud / VPS / school DB</p>
              </button>
              <button
                type="button"
                onClick={() => switchLocation('local')}
                className={`rounded-lg border px-3 py-2.5 text-left transition-colors cursor-pointer ${
                  location === 'local'
                    ? 'border-primary bg-primary/10 text-foreground'
                    : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                }`}
              >
                <p className="text-xs font-semibold">Local Host (GyuLab DB)</p>
                <p className="text-[11px] opacity-75">Auto-fill from managed databases</p>
              </button>
            </div>
          </div>

          {/* 2a. Local Managed DB Picker */}
          {location === 'local' && managedDbs.length > 0 && (
            <div className="space-y-2">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Select Local Database</p>
              <div className="grid gap-2">
                {managedDbs.map((db) => {
                  const active = selectedManagedId === db.databaseId
                  return (
                    <button
                      key={db.databaseId}
                      type="button"
                      onClick={() => pickManagedDb(db.databaseId)}
                      className={`flex items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-left transition-colors cursor-pointer ${
                        active
                          ? 'border-primary bg-primary/10 text-foreground'
                          : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                      }`}
                    >
                      <div className="min-w-0">
                        <p className="text-xs font-semibold text-foreground">
                          {engineLabel(db.engine)} {db.version} · <span className="font-mono">{db.databaseName}</span>
                        </p>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          127.0.0.1:{db.port} · Auto-filled credentials
                        </p>
                      </div>
                      <Badge variant="healthy" className="text-[10px] shrink-0">Auto-fill</Badge>
                    </button>
                  )
                })}
                <button
                  type="button"
                  onClick={() => pickManagedDb('custom')}
                  className={`rounded-lg border px-3.5 py-2 text-left text-xs transition-colors cursor-pointer ${
                    selectedManagedId === 'custom'
                      ? 'border-primary bg-primary/10 text-foreground font-medium'
                      : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                  }`}
                >
                  Custom local database (manual host / credentials)
                </button>
              </div>
            </div>
          )}

          {/* 2b. Auto-filled Managed DB Summary */}
          {useManagedAuto && selectedManaged ? (
            <div className="space-y-3">
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>Connection name</span>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder={`Local ${engineLabel(selectedManaged.engine)}`}
                  autoFocus
                />
              </label>
              <div className="rounded-lg border border-status-healthy/30 bg-status-healthy/5 p-3.5 space-y-1.5 text-xs">
                <p className="flex items-center gap-1.5 font-medium text-status-healthy">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Managed Database Auto-Configuration Ready
                </p>
                <p className="font-mono text-[11px] text-muted-foreground">
                  {engineLabel(selectedManaged.engine)} · 127.0.0.1:{selectedManaged.port} / {selectedManaged.databaseName} · TLS: disabled (loopback)
                </p>
                <p className="text-[11px] text-muted-foreground">
                  Username and password are read directly from GyuLab&apos;s protected credential store on the server — no manual copy-paste required.
                </p>
              </div>
            </div>
          ) : (
            <>
              {/* Engine & Name (Remote or Custom Local) */}
              <div className="space-y-2.5">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Database Engine</p>
                <div className="grid grid-cols-3 gap-2">
                  {engineOptions.map((opt) => {
                    const active = engine === opt.id
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          setEngine(opt.id)
                          setPort(opt.defaultPort)
                        }}
                        className={`rounded-lg border px-3 py-2 text-left transition-colors cursor-pointer ${
                          active
                            ? 'border-primary bg-primary/10 text-foreground'
                            : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                        }`}
                      >
                        <p className="text-xs font-semibold">{opt.label}</p>
                        <p className="font-mono text-[10px] opacity-75">:{opt.defaultPort}</p>
                      </button>
                    )
                  })}
                </div>

                <label className="block space-y-1 text-xs font-medium text-muted-foreground pt-1">
                  <span>Connection name</span>
                  <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={location === 'local' ? 'e.g. Local Dev Postgres' : 'e.g. Cloud Production DB'} autoFocus />
                </label>
              </div>

              {/* Network & Endpoint */}
              <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
                <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <Server className="h-3 w-3" />
                  Endpoint &amp; TLS
                </p>
                <div className="grid gap-3 sm:grid-cols-12">
                  <label className="sm:col-span-8 block space-y-1 text-xs font-medium text-muted-foreground">
                    <span>Host / IP</span>
                    <Input className="font-mono" value={host} onChange={(e) => setHost(e.target.value)} placeholder={location === 'local' ? '127.0.0.1' : 'db.example.com'} />
                  </label>
                  <label className="sm:col-span-4 block space-y-1 text-xs font-medium text-muted-foreground">
                    <span>Port</span>
                    <Input className="font-mono" inputMode="numeric" value={port} onChange={(e) => setPort(e.target.value)} placeholder="5432" />
                  </label>
                  <label className="sm:col-span-7 block space-y-1 text-xs font-medium text-muted-foreground">
                    <span>Database name</span>
                    <Input className="font-mono" value={databaseName} onChange={(e) => setDatabaseName(e.target.value)} placeholder="app_production" />
                  </label>
                  <label className="sm:col-span-5 block space-y-1 text-xs font-medium text-muted-foreground">
                    <span className="inline-flex items-center gap-1">
                      <Lock className="h-3 w-3" />
                      TLS mode
                    </span>
                    <Select className="w-full" value={tlsMode} onChange={(e) => setTlsMode(e.target.value as 'disable' | 'prefer' | 'require')}>
                      <option value="require">Require TLS</option>
                      <option value="prefer">Prefer TLS</option>
                      <option value="disable">Disable TLS</option>
                    </Select>
                  </label>
                </div>
              </div>

              {/* Credentials */}
              <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
                <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <KeyRound className="h-3 w-3" />
                  Credentials
                </p>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                    <span>Username</span>
                    <Input className="font-mono" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="db_migrator" autoComplete="off" />
                  </label>
                  <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                    <span>Password</span>
                    <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Encrypted at rest" autoComplete="new-password" />
                  </label>
                </div>
              </div>
            </>
          )}

          {create.error && (
            <div className="rounded-lg border border-status-danger/40 bg-status-danger/10 px-3 py-2 text-xs text-status-danger">
              {(create.error as Error).message}
            </div>
          )}
        </div>

        <DialogFooter className="border-t border-border pt-3.5">
          <Button variant="outline" onClick={onClose} disabled={create.isPending}>Cancel</Button>
          <Button onClick={() => create.mutate()} disabled={!canSave}>
            {create.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {useManagedAuto ? 'Link Managed DB' : 'Save Connection'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ApproveRemoteMigrationDialog({
  project,
  plan,
  onClose,
  onExecuted,
}: {
  project: Project
  plan: RemoteMigrationPlan
  onClose: () => void
  onExecuted: () => void
}) {
  const [confirmName, setConfirmName] = useState('')
  const [password, setPassword] = useState('')
  const [ackNoAutoRec, setAckNoAutoRec] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const execute = useMutation({
    mutationFn: () =>
      resourcesApi.executeRemoteDbMigration(project.name, plan.connection.id, {
        planId: plan.planId,
        confirmName: confirmName.trim(),
        password,
        allowWithoutAutoRecovery: ackNoAutoRec,
      }),
    onSuccess: (res) => {
      onExecuted()
      toast.success(res.message)
      onClose()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  const canRun =
    plan.pendingCount > 0 &&
    confirmName.trim() === plan.connection.name &&
    password.length > 0 &&
    (plan.autoRecoverySupported || ackNoAutoRec) &&
    !execute.isPending

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Review &amp; Approve Remote Migration — {plan.connection.name}</DialogTitle>
          <DialogDescription>
            {plan.appliedCount} already applied · {plan.pendingCount} pending change(s).
          </DialogDescription>
        </DialogHeader>

        {plan.pendingCount === 0 ? (
          <p className="text-sm text-status-healthy">Remote database is already up to date with all migrations.</p>
        ) : (
          <div className="space-y-3">
            <div className="rounded-lg border border-border bg-[#070709] p-3 font-mono text-xs text-zinc-300 max-h-56 overflow-y-auto space-y-2">
              {plan.pending.map((item) => (
                <div key={item.id} className="space-y-1">
                  <div className="text-primary font-semibold">-- {item.id} (sha256:{item.checksum.slice(0, 12)})</div>
                  {item.compiled.map((stmt, idx) => (
                    <div key={idx} className="whitespace-pre-wrap break-all">
                      {typeof stmt === 'string' ? stmt : JSON.stringify(stmt)}
                    </div>
                  ))}
                </div>
              ))}
            </div>

            {plan.autoRecoverySupported ? (
              <div className="rounded-lg border border-status-healthy/30 bg-status-healthy/10 p-2.5 text-xs text-status-healthy">
                Backup &amp; restore privileges verified: an automatic SHA-256 verified backup will be taken and restored automatically if migration fails.
              </div>
            ) : (
              <label className="flex items-start gap-2 rounded-lg border border-status-warning/30 bg-status-warning/10 p-2.5 text-xs text-status-warning cursor-pointer">
                <input type="checkbox" className="mt-0.5" checked={ackNoAutoRec} onChange={(e) => setAckNoAutoRec(e.target.checked)} />
                <span>Backup/restore privileges are not verified on this target. I understand automatic recovery is disabled for this run.</span>
              </label>
            )}

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>Type &quot;{plan.connection.name}&quot; to approve</span>
                <Input className="font-mono" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} placeholder={plan.connection.name} />
              </label>
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>Administrator password</span>
                <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
              </label>
            </div>
            {errorMsg && <p role="alert" className="text-xs text-status-danger">{errorMsg}</p>}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={execute.isPending}>Close</Button>
          {plan.pendingCount > 0 && (
            <Button disabled={!canRun} onClick={() => { setErrorMsg(null); execute.mutate() }}>
              {execute.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Approve &amp; Execute Migration
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
