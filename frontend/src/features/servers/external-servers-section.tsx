import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Cloud, GraduationCap, KeyRound, Loader2, Pencil, Plus, Plug, ShieldCheck, Trash2 } from 'lucide-react'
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
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import type { ExternalAuthMode, ExternalHttpsMode, ExternalProtocol, ExternalServer, ExternalServerType } from '@/types/profiles'

export function ExternalServersSection() {
  const qc = useQueryClient()
  const { data: servers = [], isLoading } = useQuery({
    queryKey: ['external-servers'],
    queryFn: resourcesApi.listExternalServers,
  })
  const [dialog, setDialog] = useState<{ mode: 'create' } | { mode: 'edit'; server: ExternalServer } | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<ExternalServer | null>(null)
  const [testingId, setTestingId] = useState<string | null>(null)

  const refresh = () => void qc.invalidateQueries({ queryKey: ['external-servers'] })

  const testMutation = useMutation({
    mutationFn: (id: string) => resourcesApi.testExternalServer(id),
    onMutate: (id) => setTestingId(id),
    onSuccess: (res) => {
      refresh()
      toast.success(`Connected to ${res.server.name}`)
    },
    onError: (e: Error) => {
      refresh()
      toast.error(e.message)
    },
    onSettled: () => setTestingId(null),
  })

  const deleteMutation = useMutation({
    mutationFn: (srv: ExternalServer) => resourcesApi.deleteExternalServer(srv.id, srv.name),
    onSuccess: (res) => {
      refresh()
      setDeleteTarget(null)
      toast.success(res.message)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Card className="overflow-hidden">
      <CardHeader className="flex-wrap">
        <div className="flex items-center gap-2">
          <Cloud className="h-4 w-4 text-primary" />
          <CardTitle>External Deployment Targets (Personal Cloud &amp; School Server)</CardTitle>
        </div>
        <Button size="sm" onClick={() => setDialog({ mode: 'create' })}>
          <Plus className="h-3.5 w-3.5" />
          Register Server
        </Button>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <Skeleton className="h-28 w-full" />
        ) : servers.length === 0 ? (
          <EmptyState
            icon={<Cloud className="h-5 w-5" />}
            title="No external servers registered"
            description="Register a Personal Cloud (SSH + Docker) or School Server (SSH / SFTP) with verified host keys to deploy externally."
          />
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {servers.map((srv) => {
              const caps = srv.capabilities ?? {}
              return (
                <div key={srv.id} className="rounded-lg border border-border bg-surface p-4 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        {srv.serverType === 'personal_cloud' ? (
                          <Cloud className="h-4 w-4 text-status-info shrink-0" />
                        ) : (
                          <GraduationCap className="h-4 w-4 text-status-warning shrink-0" />
                        )}
                        <h4 className="text-sm font-semibold text-foreground truncate">{srv.name}</h4>
                        <Badge variant={srv.connectionStatus === 'connected' ? 'healthy' : srv.connectionStatus === 'error' ? 'danger' : 'outline'}>
                          {srv.connectionStatus}
                        </Badge>
                      </div>
                      <p className="mt-1 font-mono text-xs text-muted-foreground">
                        {srv.protocol.toUpperCase()} · {srv.username}@{srv.host}:{srv.port} · {srv.baseDir}
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="outline">{srv.serverType === 'personal_cloud' ? 'Personal Cloud' : 'School Server'}</Badge>
                    {srv.hostKeyVerified ? (
                      <Badge variant="healthy">
                        <ShieldCheck className="h-3 w-3" />
                        Host key pinned
                      </Badge>
                    ) : (
                      <Badge variant="warning">Host key unverified</Badge>
                    )}
                    {Boolean(caps.docker) && <Badge variant="info">Docker</Badge>}
                    {Boolean(caps.dockerCompose) && <Badge variant="info">Compose</Badge>}
                    {Boolean(caps.caddy) && <Badge variant="outline">Caddy</Badge>}
                    {Boolean(caps.nginx) && <Badge variant="outline">Nginx</Badge>}
                    {Boolean(caps.sftp) && <Badge variant="outline">SFTP</Badge>}
                  </div>

                  {srv.hostKeyFingerprint && (
                    <p className="font-mono text-[11px] text-muted-foreground truncate">
                      Fingerprint: {srv.hostKeyFingerprint}
                    </p>
                  )}
                  {srv.lastCheckError && (
                    <p className="text-xs text-status-danger">{srv.lastCheckError}</p>
                  )}

                  <div className="flex flex-wrap items-center justify-end gap-1.5 border-t border-border pt-2.5">
                    <Button size="sm" variant="outline" disabled={testingId === srv.id} onClick={() => testMutation.mutate(srv.id)}>
                      {testingId === srv.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plug className="h-3.5 w-3.5" />}
                      Test &amp; Probe
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => setDialog({ mode: 'edit', server: srv })}>
                      <Pencil className="h-3.5 w-3.5" />
                      Edit
                    </Button>
                    <Button size="icon-sm" variant="destructive" aria-label={`Delete ${srv.name}`} onClick={() => setDeleteTarget(srv)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </CardContent>

      {dialog && (
        <ExternalServerDialog
          server={dialog.mode === 'edit' ? dialog.server : undefined}
          onClose={() => setDialog(null)}
          onSaved={refresh}
        />
      )}

      {deleteTarget && (
        <ConfirmActionDialog
          open
          onOpenChange={(open) => !open && setDeleteTarget(null)}
          title="Remove External Server"
          targetResource={deleteTarget.name}
          impactDescription="Removes the saved server registration and encrypted credentials from GyuLab. Remote files are untouched."
          confirmPhrase={deleteTarget.name}
          confirmLabel="Remove Server"
          isPending={deleteMutation.isPending}
          onConfirm={() => deleteMutation.mutateAsync(deleteTarget).then(() => undefined, () => undefined)}
        />
      )}
    </Card>
  )
}

function ExternalServerDialog({
  server,
  onClose,
  onSaved,
}: {
  server?: ExternalServer
  onClose: () => void
  onSaved: () => void
}) {
  const [name, setName] = useState(server?.name ?? '')
  const [serverType, setServerType] = useState<ExternalServerType>(server?.serverType ?? 'personal_cloud')
  const [host, setHost] = useState(server?.host ?? '')
  const [port, setPort] = useState(String(server?.port ?? 22))
  const [username, setUsername] = useState(server?.username ?? '')
  const [protocol, setProtocol] = useState<ExternalProtocol>(server?.protocol ?? 'ssh')
  const [authMode, setAuthMode] = useState<ExternalAuthMode>(server?.authMode ?? 'key')
  const [privateKey, setPrivateKey] = useState('')
  const [password, setPassword] = useState('')
  const [knownHostsLine, setKnownHostsLine] = useState('')
  const [fingerprint, setFingerprint] = useState(server?.hostKeyFingerprint ?? '')
  const [baseDir, setBaseDir] = useState(server?.baseDir ?? '/opt/gyulab')
  const [domain, setDomain] = useState(server?.settings.domain ?? '')
  const [httpsMode, setHttpsMode] = useState<ExternalHttpsMode>(server?.settings.httpsMode ?? 'none')
  const [runMode, setRunMode] = useState<'static' | 'process'>(server?.settings.runMode ?? 'static')
  const [startCommand, setStartCommand] = useState(server?.settings.startCommand ?? '')

  const scanMutation = useMutation({
    mutationFn: () => resourcesApi.scanExternalHostKey(host.trim(), Number(port) || 22),
    onSuccess: (res) => {
      setKnownHostsLine(res.knownHostsLine)
      setFingerprint(res.fingerprint)
      toast.success(`Host key scanned: ${res.fingerprint}`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const saveMutation = useMutation({
    mutationFn: () => {
      const settings =
        serverType === 'personal_cloud'
          ? { ...(domain.trim() ? { domain: domain.trim().toLowerCase() } : {}), httpsMode }
          : { runMode, ...(runMode === 'process' && startCommand.trim() ? { startCommand: startCommand.trim() } : {}) }
      const payload = {
        name: name.trim(),
        serverType,
        host: host.trim(),
        port: Number(port) || 22,
        username: username.trim(),
        protocol: serverType === 'personal_cloud' ? 'ssh' as const : protocol,
        authMode,
        ...(privateKey.trim() ? { privateKey } : {}),
        ...(password ? { password } : {}),
        ...(knownHostsLine.trim() ? { knownHostsLine: knownHostsLine.trim() } : {}),
        baseDir: baseDir.trim(),
        settings,
      }
      return server ? resourcesApi.updateExternalServer(server.id, payload) : resourcesApi.createExternalServer(payload)
    },
    onSuccess: (saved) => {
      onSaved()
      toast.success(`Server "${saved.name}" ${server ? 'updated' : 'registered'}`)
      onClose()
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{server ? `Edit ${server.name}` : 'Register External Server'}</DialogTitle>
          <DialogDescription>
            Credentials are encrypted at rest. Pin the SSH host key before connecting to enforce strict host identity verification.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Server name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Personal VPS" />
          </label>
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Server type</span>
            <Select
              className="w-full"
              disabled={Boolean(server)}
              value={serverType}
              onChange={(e) => {
                const next = e.target.value as ExternalServerType
                setServerType(next)
                if (next === 'personal_cloud') {
                  setProtocol('ssh')
                  if (!server) setBaseDir('/opt/gyulab')
                } else if (!server) {
                  setBaseDir('public_html')
                }
              }}
            >
              <option value="personal_cloud">Personal Cloud (SSH + Docker)</option>
              <option value="school_server">School Server (SSH / SFTP)</option>
            </Select>
          </label>
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Host / IP</span>
            <Input value={host} onChange={(e) => setHost(e.target.value)} placeholder="cloud.example.com" />
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label className="block space-y-1 text-xs font-medium text-muted-foreground">
              <span>Port</span>
              <Input inputMode="numeric" value={port} onChange={(e) => setPort(e.target.value)} />
            </label>
            <label className="block space-y-1 text-xs font-medium text-muted-foreground">
              <span>Protocol</span>
              <Select className="w-full" disabled={serverType === 'personal_cloud'} value={protocol} onChange={(e) => setProtocol(e.target.value as ExternalProtocol)}>
                <option value="ssh">SSH</option>
                <option value="sftp">SFTP</option>
              </Select>
            </label>
          </div>
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Username</span>
            <Input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="deploy" />
          </label>
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Base deploy directory</span>
            <Input className="font-mono" value={baseDir} onChange={(e) => setBaseDir(e.target.value)} />
          </label>
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>Authentication</span>
            <Select className="w-full" value={authMode} onChange={(e) => setAuthMode(e.target.value as ExternalAuthMode)}>
              <option value="key">SSH Private Key (Recommended)</option>
              <option value="password">Password</option>
            </Select>
          </label>
          {authMode === 'password' ? (
            <label className="block space-y-1 text-xs font-medium text-muted-foreground">
              <span>Password {server?.hasPassword ? '(leave blank to keep)' : ''}</span>
              <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
          ) : (
            <label className="block space-y-1 text-xs font-medium text-muted-foreground sm:col-span-2">
              <span>SSH Private Key {server?.hasPrivateKey ? '(leave blank to keep existing)' : ''}</span>
              <textarea
                rows={3}
                className="w-full rounded-lg border border-input bg-background px-3 py-2 font-mono text-xs text-foreground"
                placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
                value={privateKey}
                onChange={(e) => setPrivateKey(e.target.value)}
              />
            </label>
          )}

          <div className="sm:col-span-2 rounded-lg border border-border bg-surface p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-foreground flex items-center gap-1.5">
                <KeyRound className="h-3.5 w-3.5" />
                SSH Host Key Verification
              </span>
              <Button type="button" size="sm" variant="outline" disabled={!host.trim() || scanMutation.isPending} onClick={() => scanMutation.mutate()}>
                {scanMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Scan Host Key
              </Button>
            </div>
            <Input
              className="font-mono text-xs"
              value={knownHostsLine}
              onChange={(e) => setKnownHostsLine(e.target.value)}
              placeholder="Paste known_hosts line or click Scan Host Key"
            />
            {fingerprint && <p className="font-mono text-[11px] text-status-healthy">Verified fingerprint: {fingerprint}</p>}
          </div>

          {serverType === 'personal_cloud' ? (
            <>
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>External domain (optional)</span>
                <Input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="app.example.com" />
              </label>
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>HTTPS setup</span>
                <Select className="w-full" value={httpsMode} onChange={(e) => setHttpsMode(e.target.value as ExternalHttpsMode)}>
                  <option value="none">None / Manual</option>
                  <option value="caddy">Caddy (Auto HTTPS)</option>
                  <option value="nginx_certbot">Nginx + Certbot</option>
                  <option value="reverse_proxy">Existing Reverse Proxy</option>
                </Select>
              </label>
            </>
          ) : (
            <>
              <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                <span>Execution mode</span>
                <Select className="w-full" value={runMode} onChange={(e) => setRunMode(e.target.value as 'static' | 'process')}>
                  <option value="static">Static website</option>
                  <option value="process">Permitted server process</option>
                </Select>
              </label>
              {runMode === 'process' && (
                <label className="block space-y-1 text-xs font-medium text-muted-foreground">
                  <span>Allowed start command</span>
                  <Input className="font-mono" value={startCommand} onChange={(e) => setStartCommand(e.target.value)} placeholder="python3 app.py" />
                </label>
              )}
            </>
          )}
        </div>

        {saveMutation.error && (
          <div className="rounded-lg border border-status-error/40 bg-status-error/10 px-3 py-2 text-xs text-status-error">
            {(saveMutation.error as Error).message}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={saveMutation.isPending}>Cancel</Button>
          <Button onClick={() => saveMutation.mutate()} disabled={!name.trim() || !host.trim() || !username.trim() || saveMutation.isPending}>
            {saveMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {server ? 'Save Server' : 'Register Server'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
