import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Box, Copy, Cpu, GitCommitHorizontal, HardDrive, KeyRound, Loader2, Play, Plus, RefreshCw, RotateCcw, Square, Terminal, Trash2 } from 'lucide-react'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { workspaceApi } from '@/api/workspace-client'
import { useCurrentUser, usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/feedback'
import { ProjectDevelopmentDatabaseTab } from '@/features/projects/development-database-card'
import { Field, WorkspaceOperationDialog, type WorkspaceDialog } from '@/features/projects/workspace-operation-dialog'
import { formatBytes, formatTimestamp } from '@/lib/utils'
import type { Project } from '@/types/domain'
import type { WorkspaceCommandResult } from '@/types/workspace'

async function copyText(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    toast.success('Copied to clipboard')
  } catch {
    toast.error('Clipboard unavailable. Select and copy the text.')
  }
}

export function ProjectWorkspaceTab({
  project,
  initialSection = 'sandbox',
}: {
  project: Project
  initialSection?: 'sandbox' | 'development-db'
}) {
  const [section, setSection] = useState<'sandbox' | 'development-db'>(initialSection)
  const currentUser = useCurrentUser()
  const canManage = usePermission('projects:manage')
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<WorkspaceDialog | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const busyRef = useRef(false)
  const [operationError, setOperationError] = useState<string | null>(null)
  const [command, setCommand] = useState('["python", "--version"]')
  const [commandResult, setCommandResult] = useState<WorkspaceCommandResult | null>(null)
  const [offset, setOffset] = useState(0)
  const query = useQuery({
    queryKey: ['project-workspace', project.id, currentUser?.id],
    queryFn: () => workspaceApi.get(project.id),
    retry: false,
  })
  const archives = useQuery({
    queryKey: ['workspace-archives', project.name, offset, currentUser?.id],
    queryFn: () => workspaceApi.archives(project.name, offset),
    enabled: canManage, retry: false,
  })
  const workspace = query.data?.enabled ? query.data : undefined
  const activeDevDbs = workspace
    ? (workspace.developmentDatabases ?? (workspace.developmentDatabase?.engine ? [workspace.developmentDatabase] : [])).filter((d) => Boolean(d.engine))
    : []
  const showDevDbToggle = activeDevDbs.length > 0 || initialSection === 'development-db'
  const effectiveSection = showDevDbToggle ? section : 'sandbox'
  const running = workspace?.state === 'running'
  const incomplete = workspace?.state === 'provisioning' || workspace?.state === 'deleting'
  const sshCommand = workspace?.sshHost && workspace.sshPort ? `ssh -p ${workspace.sshPort} ${workspace.sshUser}@${workspace.sshHost}` : ''

  async function runAction(operation: () => Promise<unknown>, success: string, label: string) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(label)
    setOperationError(null)
    try {
      await operation()
      toast.success(success)
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Workspace operation failed'
      setOperationError(message)
      toast.error(message)
    } finally {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['project-workspace', project.id] }),
        qc.invalidateQueries({ queryKey: ['workspace-archives', project.name] }),
        qc.invalidateQueries({ queryKey: ['project-git', project.name] }),
        qc.invalidateQueries({ queryKey: ['deployments'] }),
        qc.invalidateQueries({ queryKey: ['projects'] }),
        qc.invalidateQueries({ queryKey: ['overview'] }),
      ])
      busyRef.current = false
      setBusy(null)
    }
  }

  function executeCommand(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setCommandResult(null)
    let argv: unknown
    try {
      argv = JSON.parse(command)
      if (!Array.isArray(argv) || !argv.length || argv.length > 64 || !argv.every((arg) => typeof arg === 'string' && arg.length > 0 && arg.length <= 4096 && !arg.includes('\0'))) {
        throw new Error('Enter a JSON array of 1–64 non-empty command arguments.')
      }
    } catch (error) {
      setOperationError(error instanceof Error ? error.message : 'Invalid command arguments')
      return
    }
    const args = argv as string[]
    void runAction(async () => { setCommandResult(await workspaceApi.execute(project.id, args)) }, 'Command execution completed', 'Executing in sandbox')
  }

  function refresh() {
    void query.refetch()
    if (canManage) void archives.refetch()
  }

  if (query.isLoading) return <Skeleton className="h-64 w-full" />
  if (query.isError || !query.data) return <Card className="p-6 text-center space-y-3">
    <p className="font-semibold">Failed to load workspace</p>
    <p className="text-sm text-muted-foreground">{query.error?.message ?? 'Workspace API unavailable'}</p>
    <Button size="sm" onClick={refresh}><RefreshCw className="h-4 w-4" /> Retry</Button>
  </Card>

  return (
    <div className="space-y-4">
      {showDevDbToggle && (
        <div className="inline-flex items-center rounded-lg border border-border bg-surface p-1 gap-1">
          <button
            type="button"
            onClick={() => setSection('sandbox')}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
              effectiveSection === 'sandbox' ? 'bg-background text-foreground shadow-2xs' : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Sandbox Environment
          </button>
          <button
            type="button"
            onClick={() => setSection('development-db')}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
              effectiveSection === 'development-db' ? 'bg-background text-foreground shadow-2xs' : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Development DB ({activeDevDbs.length})
          </button>
        </div>
      )}

      {effectiveSection === 'development-db' ? (
        <ProjectDevelopmentDatabaseTab project={project} />
      ) : (
        <>
      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex items-center gap-2">
            <Box className="h-4 w-4 text-primary" /><CardTitle>AI Workspace</CardTitle>
            <Badge variant={running ? 'healthy' : workspace ? 'warning' : 'outline'}>{workspace?.state.replaceAll('_', ' ') ?? 'Not enabled'}</Badge>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="ghost" title="Refresh workspace" onClick={refresh} disabled={Boolean(busy) || query.isFetching}><RefreshCw className="h-4 w-4" /> Refresh</Button>
            {canManage && workspace && !incomplete && (running
              ? <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void runAction(() => workspaceApi.stop(project.id), 'Workspace stopped', 'Stopping workspace')}><Square className="h-3.5 w-3.5" /> Stop</Button>
              : <Button size="sm" disabled={Boolean(busy)} onClick={() => void runAction(() => workspaceApi.start(project.id), 'Workspace started', 'Starting workspace')}><Play className="h-3.5 w-3.5" /> Start</Button>)}
            {canManage && !workspace && <Button size="sm" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'create' })}><Plus className="h-4 w-4" /> Create Workspace</Button>}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">Isolated development environment for {project.name}. Production containers and database connections are separate.</p>
          {busy && <div role="status" className="flex items-center gap-2 rounded-lg border border-primary/30 bg-primary/10 px-3 py-2 text-sm text-primary"><Loader2 className="h-4 w-4 animate-spin" /> {busy} — server job in progress</div>}
          {operationError && <div role="alert" className="rounded-lg border border-status-danger/30 bg-status-danger/10 p-3 text-sm text-status-danger break-words">{operationError}</div>}
          {!workspace ? <p className="text-sm text-muted-foreground">{canManage ? 'Create a workspace to access an isolated development shell.' : 'An administrator must enable a workspace for this project.'}</p> : <>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { label: 'CPU limit', value: `${workspace.cpu} vCPU`, icon: <Cpu className="h-4 w-4" /> },
                { label: 'RAM limit', value: `${workspace.memoryMiB} MiB`, icon: <Box className="h-4 w-4" /> },
                { label: 'Disk quota', value: `${workspace.diskMiB} MiB`, icon: <HardDrive className="h-4 w-4" /> },
                { label: 'Processes', value: workspace.pids, icon: <Terminal className="h-4 w-4" /> },
              ].map((stat) => <div key={stat.label} className="rounded-lg border border-border bg-surface p-3 space-y-2">
                <div className="flex items-center gap-1.5 text-xs text-muted-foreground">{stat.icon}{stat.label}</div>
                <p className="font-mono text-lg font-semibold">{stat.value}</p>
              </div>)}
            </div>
            {workspace.linuxUser && <p className="text-xs text-muted-foreground">Linux identity <span className="font-mono text-foreground">{workspace.linuxUser}</span></p>}
            {canManage && !incomplete && <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'limits' })}>Edit resource limits</Button>}
            {incomplete && <p className="text-xs text-status-warning">This workspace has an incomplete provisioning or deletion record. An administrator can attempt the archive and deletion operation.</p>}
          </>}
        </CardContent>
      </Card>

      {workspace && !incomplete && <>
        {activeDevDbs.length > 0 && (
          <Card className="flex flex-wrap items-center justify-between gap-3 p-4">
            <p className="text-sm text-muted-foreground">
              {activeDevDbs.length} legacy development database(s) configured for this workspace.
            </p>
            <Button size="sm" variant="outline" onClick={() => setSection('development-db')}>Manage / Remove Development DB</Button>
          </Card>
        )}
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-2"><KeyRound className="h-4 w-4 text-primary" /> Private SSH & Access</CardTitle>
            {canManage && <Button size="sm" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'grant' })}><Plus className="h-4 w-4" /> Grant Access</Button>}
          </CardHeader>
          <CardContent className="space-y-4">
            <div>
              <p className="mb-1.5 text-xs font-medium text-muted-foreground">Tailscale SSH command</p>
              <div className="flex items-center gap-2 rounded-lg border border-border bg-background px-3 py-2">
                <code className="min-w-0 flex-1 break-all text-xs font-mono">{sshCommand || 'SSH endpoint unavailable'}</code>
                <Button variant="ghost" size="icon-sm" title="Copy SSH command" disabled={!sshCommand} onClick={() => void copyText(sshCommand)}><Copy className="h-4 w-4" /></Button>
              </div>
              <p className="mt-2 text-xs text-muted-foreground">Connect with an approved private key from your Tailscale device. The workspace must be running.</p>
            </div>
            {workspace.hostPublicKey && <details className="text-xs">
              <summary className="cursor-pointer text-muted-foreground">SSH host public key · verify before trusting the host</summary>
              <div className="mt-2 flex items-center gap-2 rounded-lg border border-border p-2">
                <code className="min-w-0 flex-1 break-all">{workspace.hostPublicKey}</code>
                <Button variant="ghost" size="icon-sm" title="Copy host public key" onClick={() => void copyText(workspace.hostPublicKey!)}><Copy className="h-4 w-4" /></Button>
              </div>
            </details>}
            {canManage && <div className="space-y-2">
              <p className="text-sm font-medium">Access grants</p>
              {!(workspace.grants ?? []).length ? <p className="text-xs text-muted-foreground">No SSH access has been granted.</p> : <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="text-muted-foreground border-b border-border"><tr><th className="py-2 pr-3">Grant</th><th className="py-2 pr-3">Type</th><th className="py-2 pr-3">Expires</th><th className="py-2 pr-3">Status</th><th className="py-2 text-right">Action</th></tr></thead>
                  <tbody>{workspace.grants?.map((grant) => <tr key={grant.id} className="border-b border-border last:border-b-0">
                    <td className="py-2 pr-3 break-words">{grant.label}</td><td className="pr-3">{grant.kind === 'ai' ? 'AI agent' : 'Human'}</td>
                    <td className="pr-3 whitespace-nowrap">{formatTimestamp(new Date(grant.expires * 1000).toISOString())}</td>
                    <td className="pr-3"><Badge variant={grant.active ? 'healthy' : 'outline'}>{grant.revoked ? 'Revoked' : grant.active ? 'Active' : 'Inactive'}</Badge></td>
                    <td className="text-right">{!grant.revoked && <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'revoke', grant })}>Revoke</Button>}</td>
                  </tr>)}</tbody>
                </table>
              </div>}
            </div>}
          </CardContent>
        </Card>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader><CardTitle className="flex items-center gap-2"><Terminal className="h-4 w-4 text-primary" /> Sandbox Command</CardTitle></CardHeader>
            <CardContent>
              <form className="space-y-3" onSubmit={executeCommand}>
                <p className="text-xs text-muted-foreground">{canManage ? 'Commands execute as the workspace user inside its container.' : 'An active human access grant is required. The server checks authorization before execution.'}</p>
                <Field label="Command arguments (JSON array)">
                  <textarea className="w-full rounded-lg border border-input bg-background p-3 font-mono text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30" rows={3} value={command} onChange={(e) => setCommand(e.target.value)} disabled={Boolean(busy)} spellCheck={false} />
                </Field>
                <div className="flex flex-wrap items-center gap-2">
                  <Button type="submit" size="sm" disabled={!running || Boolean(busy)}><Play className="h-3.5 w-3.5" /> Execute</Button>
                  <Button type="button" size="sm" variant="ghost" disabled={Boolean(busy)} onClick={() => setCommand('["python", "--version"]')}>Python version</Button>
                </div>
                {!running && <p className="text-xs text-status-warning">Start the workspace to run commands.</p>}
                {commandResult && <div className="rounded-lg border border-border overflow-hidden">
                  <div className="flex items-center justify-between gap-2 bg-surface px-3 py-2">
                    <span className="text-xs text-muted-foreground">Output</span>
                    <Badge variant={commandResult.exitCode === 0 ? 'healthy' : 'danger'}>Exit {commandResult.exitCode}</Badge>
                  </div>
                  <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words bg-background p-3 font-mono text-xs">{commandResult.output || '(No output)'}</pre>
                  {commandResult.truncated && <p className="border-t border-border p-2 text-xs text-status-warning">Output truncated at server limit.</p>}
                </div>}
              </form>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle className="flex items-center gap-2"><Box className="h-4 w-4 text-primary" /> Sandbox Packages</CardTitle>
              {canManage && <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'packages' })}>Manage</Button>}
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex flex-wrap gap-2">
                {workspace.packages.length ? workspace.packages.map((name) => <Badge key={name} variant="outline" className="font-mono">{name}</Badge>) : <p className="text-xs text-muted-foreground">No additional system packages installed.</p>}
              </div>
              <p className="text-xs text-muted-foreground">Python and Node.js are available in the base image. Install project dependencies in the development disk using the sandbox shell.</p>
              <div className="space-y-2 text-xs">
                <code className="block whitespace-pre-wrap break-all rounded-lg border border-border bg-background p-2">python -m venv /workspace/.venv</code>
                <code className="block whitespace-pre-wrap break-all rounded-lg border border-border bg-background p-2">/workspace/.venv/bin/pip install &lt;package&gt;</code>
                <code className="block whitespace-pre-wrap break-all rounded-lg border border-border bg-background p-2">npm install &lt;package&gt;</code>
              </div>
            </CardContent>
          </Card>
        </div>

        {canManage && <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><GitCommitHorizontal className="h-4 w-4 text-primary" /> Promote to Production</CardTitle>
            <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'promote' })}>Promote Commit</Button>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">Commit and push development changes to the configured Git repository. Promote an approved commit through the existing deployment pipeline. <Link className="text-primary hover:underline" to={`/projects/${encodeURIComponent(project.name)}?tab=deployments`}>Git & Deployment</Link> manages rollback and repository settings.</CardContent>
        </Card>}
      </>}

      {canManage && <Card>
        <CardHeader><CardTitle className="flex items-center gap-2"><Archive className="h-4 w-4 text-primary" /> Workspace Recovery</CardTitle>
          {workspace && <Button size="sm" variant="destructive" disabled={Boolean(busy)} onClick={() => setDialog({ kind: 'delete' })}><Trash2 className="h-3.5 w-3.5" /> Archive & Delete</Button>}
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-muted-foreground">Deleting a workspace creates a verified compressed recovery archive, subject to the server retention policy. Restore an available archive when no workspace is enabled.</p>
          {archives.isLoading ? <Skeleton className="h-14 w-full" /> : archives.isError ? (
            <div className="flex items-center justify-between gap-2 text-xs text-status-danger">{archives.error.message}<Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void archives.refetch()}>Retry</Button></div>
          ) : !archives.data?.items.length ? <p className="text-xs text-muted-foreground">No recovery archives found.</p> : <>
            <div className="space-y-2">
              {archives.data.items.map((archive) => <div key={archive.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border p-3">
                <div className="min-w-0 space-y-1">
                  <p className="font-mono text-xs break-all">{archive.id.replace(/^recycle-workspace:/, '')}</p>
                  <p className="text-xs text-muted-foreground">{formatTimestamp(archive.createdAt)} · {formatBytes(archive.sizeBytes)}</p>
                  <p className="text-xs text-muted-foreground">{archive.pinned ? 'Pinned' : archive.expiresAt ? `Expires ${formatTimestamp(archive.expiresAt)}` : 'No expiry recorded'}</p>
                </div>
                <div className="flex items-center gap-2"><Badge variant={archive.state === 'available' ? 'healthy' : 'outline'}>{archive.state}</Badge><Button variant="outline" size="sm" disabled={Boolean(workspace || busy) || archive.state !== 'available'} onClick={() => setDialog({ kind: 'restore', archive })}><RotateCcw className="h-3.5 w-3.5" /> Restore</Button></div>
              </div>)}
            </div>
            {archives.data.total > archives.data.limit && <div className="flex justify-between items-center gap-2 text-xs text-muted-foreground">
              <Button size="sm" variant="outline" disabled={offset === 0 || Boolean(busy)} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</Button>
              {offset + 1}–{Math.min(offset + 20, archives.data.total)} of {archives.data.total}
              <Button size="sm" variant="outline" disabled={offset + 20 >= archives.data.total || Boolean(busy)} onClick={() => setOffset(offset + 20)}>Next</Button>
            </div>}
          </>}
        </CardContent>
      </Card>}

      {dialog && <WorkspaceOperationDialog key={dialog.kind} project={project} workspace={workspace} dialog={dialog} close={() => setDialog(null)} submit={(operation, success, label) => void runAction(operation, success, label)} />}
        </>
      )}
    </div>
  )
}
