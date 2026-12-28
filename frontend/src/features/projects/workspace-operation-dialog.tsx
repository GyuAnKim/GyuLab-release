import { useQuery } from '@tanstack/react-query'
import { Plus, Trash2 } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { usersApi } from '@/api/auth-client'
import { resourcesApi } from '@/api/resources-client'
import { workspaceApi } from '@/api/workspace-client'
import { useCurrentUser } from '@/components/auth/permission-guard'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatBytes, formatTimestamp } from '@/lib/utils'
import type { Project } from '@/types/domain'
import type { Workspace, WorkspaceArchive, WorkspaceGrant, WorkspaceLimits } from '@/types/workspace'

type ActiveWorkspace = Extract<Workspace, { enabled: true }>
export type WorkspaceDialog =
  | { kind: 'create' | 'limits' | 'packages' | 'grant' | 'delete' | 'promote' }
  | { kind: 'revoke'; grant: WorkspaceGrant }
  | { kind: 'restore'; archive: WorkspaceArchive }

const descriptions: Record<WorkspaceDialog['kind'], [string, string]> = {
  create: ['Create AI Workspace', 'Allocate an isolated development disk, Linux identity and container image. Start the workspace after provisioning completes.'],
  limits: ['Update resource limits', 'The workspace will stop. Start it again after applying the limits. Disk capacity is fixed at creation.'],
  packages: ['Manage sandbox packages', 'Rebuild the development image with the selected packages. The workspace will stop and its development data will be retained.'],
  grant: ['Grant workspace access', 'Authorize an Ed25519 public key for a limited period. The user or AI agent keeps its private key.'],
  revoke: ['Revoke workspace access', 'The key will be revoked. A running workspace will restart to terminate existing SSH sessions.'],
  delete: ['Delete AI Workspace', 'Create and verify a recovery archive, then remove the development environment and revoke SSH grants.'],
  restore: ['Restore AI Workspace', 'Create a stopped workspace from the verified recovery archive. Previous SSH grants must be created again.'],
  promote: ['Promote Git commit to production', 'Deploy an explicit commit from the configured Git repository through the existing production deployment and rollback pipeline.'],
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="flex min-w-0 flex-col gap-1.5 text-xs font-medium text-muted-foreground">{label}{children}</label>
}

interface HumanGrantRow {
  rowId: string
  userId: string
  label: string
  publicKey: string
}

const ED25519_RE = /^ssh-ed25519\s+[A-Za-z0-9+/]+={0,2}(?:\s+[^\r\n]*)?$/

export function WorkspaceOperationDialog({ project, workspace, dialog, close, submit }: {
  project: Project
  workspace?: ActiveWorkspace
  dialog: WorkspaceDialog
  close: () => void
  submit: (operation: () => Promise<unknown>, success: string, label: string) => void
}) {
  const [limits, setLimits] = useState<WorkspaceLimits>(workspace ? {
    cpu: workspace.cpu, memoryMiB: workspace.memoryMiB, diskMiB: workspace.diskMiB, pids: workspace.pids,
  } : { cpu: 1, memoryMiB: 1024, diskMiB: 4096, pids: 128 })
  const [packages, setPackages] = useState<string[]>(workspace?.packages ?? [])
  const [kind, setKind] = useState<'human' | 'ai'>('human')
  const [humanRows, setHumanRows] = useState<HumanGrantRow[]>([{ rowId: 'row-1', userId: '', label: '', publicKey: '' }])
  const [label, setLabel] = useState('')
  const [publicKey, setPublicKey] = useState('')
  const [hours, setHours] = useState(24)
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [commitSha, setCommitSha] = useState('')
  const needsPassword = ['grant', 'revoke', 'delete', 'restore', 'promote'].includes(dialog.kind)
  const needsConfirmation = ['delete', 'restore', 'promote'].includes(dialog.kind)

  const user = useCurrentUser()
  const users = useQuery({ queryKey: ['workspace-eligible-users', user?.id], queryFn: usersApi.listUsers, enabled: dialog.kind === 'grant', retry: false })
  const eligible = (users.data ?? []).filter((u) => !u.disabled && !u.mustChangePassword &&
    (!u.expiresAt || new Date(u.expiresAt).getTime() > Date.now()) &&
    (u.role === 'admin' || u.assignedProjects.includes(project.name)))
  const git = useQuery({ queryKey: ['project-git', project.name], queryFn: () => resourcesApi.getProjectGit(project.name), enabled: dialog.kind === 'promote', retry: false })
  const commits = useQuery({
    queryKey: ['workspace-git-commits', project.name, git.data?.branch],
    queryFn: () => resourcesApi.listGitCommits(project.name, git.data?.branch, 20),
    enabled: dialog.kind === 'promote' && Boolean(git.data?.connected), retry: false,
  })

  const validLimits = limits.cpu >= 0.25 && limits.cpu <= 2 &&
    Number.isInteger(limits.memoryMiB) && limits.memoryMiB >= 256 && limits.memoryMiB <= 2048 &&
    Number.isInteger(limits.diskMiB) && limits.diskMiB >= 256 && limits.diskMiB <= 4096 &&
    Number.isInteger(limits.pids) && limits.pids >= 32 && limits.pids <= 256
  const validHours = Number.isInteger(hours) && hours >= 1 && hours <= (kind === 'ai' ? 24 : 720)
  const validAiGrant = label.trim().length > 0 && label.trim().length <= 80 && ED25519_RE.test(publicKey.trim())
  const validHumanGrants =
    humanRows.length > 0 &&
    humanRows.every(
      (row) =>
        eligible.some((u) => u.id === row.userId) &&
        row.label.trim().length > 0 &&
        row.label.trim().length <= 80 &&
        ED25519_RE.test(row.publicKey.trim()),
    )
  const validGrant = validHours && (kind === 'ai' ? validAiGrant : validHumanGrants)
  const canSubmit = (!needsPassword || password.length > 0) &&
    (!needsConfirmation || confirmation.trim() === project.name) &&
    (!['create', 'limits'].includes(dialog.kind) || validLimits) &&
    (dialog.kind !== 'grant' || validGrant) &&
    (dialog.kind !== 'promote' || Boolean(git.data?.connected) && /^[a-f0-9]{40}$/.test(commitSha.trim()))

  const updateHumanRow = (rowId: string, patch: Partial<HumanGrantRow>) => {
    setHumanRows((rows) => rows.map((r) => (r.rowId === rowId ? { ...r, ...patch } : r)))
  }

  const addHumanRow = () => {
    setHumanRows((rows) => [...rows, { rowId: `row-${Date.now()}-${rows.length}`, userId: '', label: '', publicKey: '' }])
  }

  const removeHumanRow = (rowId: string) => {
    setHumanRows((rows) => (rows.length > 1 ? rows.filter((r) => r.rowId !== rowId) : rows))
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canSubmit) return
    const id = project.id
    const approvedPassword = password
    setPassword('')
    close()
    switch (dialog.kind) {
      case 'create': submit(() => workspaceApi.create(id, limits), 'Workspace created', 'Provisioning workspace'); break
      case 'limits': submit(() => workspaceApi.setLimits(id, { cpu: limits.cpu, memoryMiB: limits.memoryMiB, pids: limits.pids }), 'Resource limits updated', 'Updating limits'); break
      case 'packages': submit(() => workspaceApi.setPackages(id, packages), 'Sandbox image rebuilt', 'Rebuilding sandbox image'); break
      case 'grant':
        if (kind === 'ai') {
          submit(
            () => workspaceApi.grant(id, { kind: 'ai', label: label.trim(), publicKey: publicKey.trim(), hours, password: approvedPassword }),
            'AI agent workspace access granted',
            'Granting access',
          )
        } else {
          const batch = humanRows.map((row) => ({
            kind: 'human' as const,
            userId: row.userId,
            label: row.label.trim(),
            publicKey: row.publicKey.trim(),
            hours,
            password: approvedPassword,
          }))
          submit(
            async () => {
              for (const entry of batch) {
                await workspaceApi.grant(id, entry)
              }
            },
            batch.length === 1 ? 'Workspace access granted' : `Workspace access granted to ${batch.length} users`,
            batch.length === 1 ? 'Granting access' : `Granting access (${batch.length} users)`,
          )
        }
        break
      case 'revoke': submit(() => workspaceApi.revoke(id, dialog.grant.id, approvedPassword), 'Workspace access revoked', 'Revoking access'); break
      case 'delete': submit(() => workspaceApi.delete(id, confirmation.trim(), approvedPassword), 'Workspace archived and deleted', 'Archiving workspace'); break
      case 'restore': submit(() => workspaceApi.restore(id, dialog.archive.id.replace(/^recycle-workspace:/, ''), confirmation.trim(), approvedPassword), 'Workspace restored', 'Restoring workspace'); break
      case 'promote': submit(() => workspaceApi.promote(id, commitSha.trim(), confirmation.trim(), approvedPassword), 'Production deployment completed', 'Deploying Git commit'); break
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) close() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{descriptions[dialog.kind][0]}</DialogTitle>
          <DialogDescription>{descriptions[dialog.kind][1]}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={handleSubmit}>
          <div className="rounded-lg border border-border bg-surface px-3 py-2 text-xs flex justify-between gap-2">
            <span className="text-muted-foreground">Project</span><span className="font-mono break-all">{project.name}</span>
          </div>
          {(dialog.kind === 'create' || dialog.kind === 'limits') && <div className="grid grid-cols-2 gap-3">
            {([{ key: 'cpu', label: 'CPU (vCPU)', min: .25, max: 2, step: .25 },
              { key: 'memoryMiB', label: 'RAM (MiB)', min: 256, max: 2048, step: 1 },
              { key: 'diskMiB', label: 'Disk (MiB)', min: 256, max: 4096, step: 1 },
              { key: 'pids', label: 'Process limit', min: 32, max: 256, step: 1 }] as const).map((field) =>
              <Field key={field.key} label={field.label}>
                <Input required type="number" min={field.min} max={field.max} step={field.step} value={limits[field.key] || ''}
                  disabled={field.key === 'diskMiB' && dialog.kind === 'limits'}
                  onChange={(e) => setLimits({ ...limits, [field.key]: Number(e.target.value) })} />
              </Field>)}
          </div>}
          {dialog.kind === 'packages' && <div className="grid grid-cols-2 gap-2">
            {(workspace?.allowedPackages ?? []).map((name) => <label key={name} className="flex items-center gap-2 rounded-lg border border-border p-3 text-sm font-mono cursor-pointer">
              <input type="checkbox" className="accent-primary" checked={packages.includes(name)} onChange={(e) =>
                setPackages((current) => e.target.checked ? [...current, name] : current.filter((item) => item !== name))} />{name}
            </label>)}
          </div>}
          {dialog.kind === 'grant' && <>
            <Field label="Access type">
              <Select className="w-full" value={kind} onChange={(e) => { setKind(e.target.value as 'human' | 'ai'); setHours(24) }}>
                <option value="human">Human user(s)</option>
                <option value="ai">AI agent</option>
              </Select>
            </Field>
            {kind === 'human' ? (
              <div className="space-y-3">
                {humanRows.map((row, index) => {
                  const chosenElsewhere = new Set(humanRows.filter((r) => r.rowId !== row.rowId && r.userId).map((r) => r.userId))
                  return (
                    <div key={row.rowId} className="rounded-lg border border-border bg-surface p-3 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                          User #{index + 1}
                        </span>
                        {humanRows.length > 1 && (
                          <Button
                            type="button"
                            size="icon-sm"
                            variant="ghost"
                            className="h-6 w-6 text-muted-foreground hover:text-status-danger"
                            aria-label={`Remove user ${index + 1}`}
                            onClick={() => removeHumanRow(row.rowId)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        )}
                      </div>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <Field label="Assigned user">
                          <Select
                            className="w-full"
                            required
                            value={row.userId}
                            onChange={(e) => {
                              const nextUid = e.target.value
                              const found = eligible.find((u) => u.id === nextUid)
                              updateHumanRow(row.rowId, {
                                userId: nextUid,
                                label: row.label.trim() ? row.label : found ? `${found.name} laptop` : '',
                              })
                            }}
                          >
                            <option value="">{users.isLoading ? 'Loading users…' : 'Select user'}</option>
                            {eligible
                              .filter((u) => u.id === row.userId || !chosenElsewhere.has(u.id))
                              .map((u) => (
                                <option key={u.id} value={u.id}>{u.name} ({u.email})</option>
                              ))}
                          </Select>
                          {users.isError && <span className="text-status-danger">{users.error.message}</span>}
                        </Field>
                        <Field label="Grant label">
                          <Input
                            required
                            maxLength={80}
                            value={row.label}
                            onChange={(e) => updateHumanRow(row.rowId, { label: e.target.value })}
                            placeholder="Developer laptop"
                          />
                        </Field>
                      </div>
                      <Field label="Ed25519 public key">
                        <textarea
                          required
                          rows={2}
                          maxLength={4096}
                          className="w-full resize-y rounded-lg border border-input bg-background p-2 font-mono text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30"
                          placeholder="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... device"
                          value={row.publicKey}
                          onChange={(e) => updateHumanRow(row.rowId, { publicKey: e.target.value })}
                        />
                      </Field>
                    </div>
                  )
                })}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-[11px] text-muted-foreground">
                    Each user gets an independent SSH grant for audit &amp; individual revocation.
                  </p>
                  {humanRows.length < Math.min(8, Math.max(1, eligible.length)) && (
                    <Button type="button" size="sm" variant="outline" className="h-7 px-2.5 text-xs" onClick={addHumanRow}>
                      <Plus className="h-3.5 w-3.5" />
                      Add another user
                    </Button>
                  )}
                </div>
              </div>
            ) : (
              <>
                <Field label="Grant label">
                  <Input required maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="AI development agent" />
                </Field>
                <Field label="Ed25519 public key">
                  <textarea
                    required
                    rows={3}
                    maxLength={4096}
                    className="w-full resize-y rounded-lg border border-input bg-background p-2 font-mono text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30"
                    placeholder="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... device"
                    value={publicKey}
                    onChange={(e) => setPublicKey(e.target.value)}
                  />
                </Field>
              </>
            )}
            <Field label={`Expiration (1–${kind === 'ai' ? 24 : 720} hours)`}>
              <Input required type="number" min={1} max={kind === 'ai' ? 24 : 720} value={hours || ''} onChange={(e) => setHours(Number(e.target.value))} />
            </Field>
          </>}
          {dialog.kind === 'revoke' && <p className="text-sm">Access grant <span className="font-mono">{dialog.grant.label}</span></p>}
          {dialog.kind === 'restore' && <div className="rounded-lg border border-border p-3 space-y-1 text-xs">
            <p className="font-mono break-all">{dialog.archive.id.replace(/^recycle-workspace:/, '')}</p>
            <p className="text-muted-foreground">{formatTimestamp(dialog.archive.createdAt)} · {formatBytes(dialog.archive.sizeBytes)}</p>
          </div>}
          {dialog.kind === 'promote' && (git.isLoading ? <p className="text-sm">Loading repository…</p> : !git.data?.connected ?
            <p className="text-sm text-status-warning">{git.isError ? git.error.message : 'Connect a repository in Git & Deployment before promoting a commit.'}</p> : <>
              <p className="text-xs text-muted-foreground break-all">{git.data.repoUrl} · {git.data.branch}</p>
              {Boolean(commits.data?.commits.length) && <Field label="Recent commits"><Select className="w-full" value={commits.data?.commits.some((commit) => commit.sha === commitSha) ? commitSha : ''} onChange={(e) => setCommitSha(e.target.value)}>
                <option value="">Choose a commit</option>
                {commits.data?.commits.map((commit) => <option key={commit.sha} value={commit.sha}>{commit.sha.slice(0, 7)} · {commit.message.slice(0, 70)}</option>)}
              </Select></Field>}
              <Field label="Full commit SHA"><Input required maxLength={40} className="font-mono" value={commitSha} onChange={(e) => setCommitSha(e.target.value)} placeholder="40-character Git commit SHA" /></Field>
            </>)}
          {needsConfirmation && <Field label={`Type ${project.name} to confirm`}><Input required autoComplete="off" className="font-mono" value={confirmation} onChange={(e) => setConfirmation(e.target.value)} /></Field>}
          {needsPassword && <Field label="Administrator password"><Input required type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={close}>Cancel</Button>
            <Button type="submit" variant={dialog.kind === 'delete' || dialog.kind === 'revoke' ? 'destructive' : 'default'} disabled={!canSubmit}>
              {dialog.kind === 'create' ? 'Create workspace' : dialog.kind === 'promote' ? 'Deploy commit' : dialog.kind === 'delete' ? 'Archive & delete' : 'Confirm'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
