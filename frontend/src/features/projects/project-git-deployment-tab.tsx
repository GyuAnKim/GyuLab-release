import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  ExternalLink,
  FileCode2,
  GitBranch,
  GitCommitHorizontal,
  KeyRound,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Settings2,
  ShieldCheck,
  Trash2,
  Unplug,
  Webhook,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import { Skeleton } from '@/components/ui/feedback'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { cn, formatDuration, formatRelativeTime } from '@/lib/utils'
import type { Deployment, GitAuthMode, MigrationPlan, Project } from '@/types/domain'

const PHASE_LABELS: Record<string, string> = {
  queued: '1/6 Queued in worker',
  fetching: '1/6 Fetching Git commit',
  preparing: '2/6 Validating isolated workspace',
  building: '3/6 Building Docker image (live service online)',
  snapshotting: '4/6 Saving rollback snapshot',
  health_checking: '5/6 Switching container & checking /health',
  finalizing: '6/6 Applying 2-version retention',
  completed: 'Completed',
  failed: 'Failed (existing service preserved)',
}

function triggerLabel(trigger?: string) {
  if (trigger === 'auto') return { label: 'Auto', variant: 'info' as const }
  if (trigger === 'rollback') return { label: 'Rollback', variant: 'warning' as const }
  if (trigger === 'system') return { label: 'Core', variant: 'outline' as const }
  return { label: 'Manual', variant: 'default' as const }
}

export function ProjectGitDeploymentTab({ project }: { project: Project }) {
  const qc = useQueryClient()
  const canManage = usePermission('deployments:manage')

  const [repoUrlDraft, setRepoUrlDraft] = useState<string | null>(null)
  const [authModeDraft, setAuthModeDraft] = useState<GitAuthMode | null>(null)
  const [branchDraft, setBranchDraft] = useState<string | null>(null)
  const [appPathDraft, setAppPathDraft] = useState<string | null>(null)

  const [revealedWebhookSecret, setRevealedWebhookSecret] = useState<string | null>(null)
  const [showAutoConfig, setShowAutoConfig] = useState(false)
  const [showYaml, setShowYaml] = useState(false)
  const [showAllCommits, setShowAllCommits] = useState(false)
  const [expandedDeployId, setExpandedDeployId] = useState<string | null>(null)
  const [migrationPlan, setMigrationPlan] = useState<MigrationPlan | null>(null)
  const [migrationConfirm, setMigrationConfirm] = useState('')
  const [migrationPassword, setMigrationPassword] = useState('')
  const [disconnectOpen, setDisconnectOpen] = useState(false)
  const [deleteKeyOpen, setDeleteKeyOpen] = useState(false)
  const [rollbackTarget, setRollbackTarget] = useState<{
    backupId?: string
    deploymentId?: string
    version: string
    commitSha: string
  } | null>(null)

  const { data: git, isLoading: gitLoading } = useQuery({
    queryKey: ['project-git', project.name],
    queryFn: () => resourcesApi.getProjectGit(project.name),
    refetchInterval: (query) => (query.state.data?.activeDeployment ? 1500 : false),
  })

  const hasActiveBuild = Boolean(git?.activeDeployment)

  const { data: deployments = [] } = useQuery({
    queryKey: ['deployments', project.name],
    queryFn: () => resourcesApi.listDeployments(project.name),
    refetchInterval: (query) =>
      hasActiveBuild || query.state.data?.some((d) => d.status === 'building') ? 1500 : false,
  })

  const {
    data: branchData,
    isFetching: branchesFetching,
    refetch: refetchBranches,
  } = useQuery({
    queryKey: ['project-git-branches', project.name],
    queryFn: () => resourcesApi.listGitBranches(project.name),
    enabled: Boolean(git?.connected),
    retry: false,
  })

  const repoUrl = repoUrlDraft ?? (git?.repoUrl || project.repoUrl || '')
  const authMode: GitAuthMode = authModeDraft ?? (git?.authMode || 'public')
  const branchInput = branchDraft ?? (git?.branch || project.gitBranch || 'main')
  const appPathInput = appPathDraft ?? (git?.appPath || '.')
  const activeBranch = git?.branch || branchInput || 'main'

  const {
    data: commitData,
    isFetching: commitsFetching,
    refetch: refetchCommits,
  } = useQuery({
    queryKey: ['project-git-commits', project.name, activeBranch],
    queryFn: () => resourcesApi.listGitCommits(project.name, activeBranch, 15),
    enabled: Boolean(git?.connected),
    retry: false,
  })

  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
    void qc.invalidateQueries({ queryKey: ['project-git-branches', project.name] })
    void qc.invalidateQueries({ queryKey: ['project-git-commits', project.name] })
    void qc.invalidateQueries({ queryKey: ['deployments', project.name] })
    void qc.invalidateQueries({ queryKey: ['deployments'] })
    void qc.invalidateQueries({ queryKey: ['projects'] })
    void qc.invalidateQueries({ queryKey: ['projects', project.name] })
    void qc.invalidateQueries({ queryKey: ['overview'] })
  }

  const saveGitMutation = useMutation({
    mutationFn: (verify: boolean) =>
      resourcesApi.saveProjectGit(project.name, {
        repoUrl: repoUrl.trim(),
        authMode,
        branch: branchInput.trim() || 'main',
        appPath: appPathInput.trim() || '.',
        verify,
      }),
    onSuccess: (updated, verify) => {
      setRepoUrlDraft(updated.repoUrl)
      setAuthModeDraft(updated.authMode)
      setBranchDraft(updated.branch)
      setAppPathDraft(updated.appPath)
      invalidateAll()
      toast.success(verify ? 'Repository connected and verified' : 'Repository configuration saved')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const testGitMutation = useMutation({
    mutationFn: () =>
      resourcesApi.testProjectGit(project.name, {
        repoUrl: repoUrl.trim() || git?.repoUrl,
        authMode,
        branch: branchInput.trim() || git?.branch,
      }),
    onSuccess: (res) => {
      if (res.git.branch) setBranchDraft(res.git.branch)
      invalidateAll()
      toast.success(`Connection verified (${res.branches.length} remote branch(es) found)`)
    },
    onError: (e: Error) => {
      void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
      toast.error(e.message)
    },
  })

  const disconnectMutation = useMutation({
    mutationFn: () => resourcesApi.disconnectProjectGit(project.name),
    onSuccess: () => {
      setRepoUrlDraft('')
      setRevealedWebhookSecret(null)
      setDisconnectOpen(false)
      invalidateAll()
      toast.success('GitHub repository disconnected')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const generateKeyMutation = useMutation({
    mutationFn: () => resourcesApi.generateDeployKey(project.name),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
      toast.success('Project SSH Deploy Key generated')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deleteKeyMutation = useMutation({
    mutationFn: () => resourcesApi.deleteDeployKey(project.name),
    onSuccess: () => {
      setDeleteKeyOpen(false)
      void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
      toast.success('SSH Deploy Key deleted')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const switchBranchMutation = useMutation({
    mutationFn: (nextBranch: string) =>
      resourcesApi.saveProjectGit(project.name, {
        repoUrl: git?.repoUrl ?? repoUrl.trim(),
        authMode: git?.authMode ?? authMode,
        branch: nextBranch,
        appPath: git?.appPath ?? appPathInput,
        verify: true,
      }),
    onSuccess: (updated) => {
      setBranchDraft(updated.branch)
      invalidateAll()
      toast.success(`Switched deployment branch to "${updated.branch}"`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deployMutation = useMutation({
    mutationFn: (input?: { branch?: string; commitSha?: string; migrationPlanId?: string; confirmName?: string; password?: string }) => {
      void window.setTimeout(() => {
        void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
        void qc.invalidateQueries({ queryKey: ['deployments', project.name] })
      }, 600)
      return resourcesApi.deployProjectGit(project.name, input)
    },
    onSuccess: (res) => {
      invalidateAll()
      toast.success(res.message)
    },
    onError: (e: Error) => {
      invalidateAll()
      toast.error(e.message)
    },
  })

  const migrationPreview = useMutation({
    mutationFn: (input: { branch?: string; commitSha?: string }) => resourcesApi.previewProjectMigrations(project.name, input),
    onSuccess: (plan) => {
      setMigrationConfirm('')
      setMigrationPassword('')
      if (!plan.pending.length) deployMutation.mutate({ branch: plan.branch, commitSha: plan.commitSha })
      else setMigrationPlan(plan)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const migrationRecovery = useMutation({
    mutationFn: (input: { confirmName: string; password: string }) => resourcesApi.recoverProjectMigration(project.name, input),
    onSuccess: (result) => {
      invalidateAll()
      toast.success(result.message)
    },
    onError: (e: Error) => {
      invalidateAll()
      toast.error(e.message)
    },
  })

  const autoDeployMutation = useMutation({
    mutationFn: (enabled: boolean) => resourcesApi.setProjectAutoDeploy(project.name, enabled),
    onSuccess: (res, enabled) => {
      if (res.webhookSecret) {
        setRevealedWebhookSecret(res.webhookSecret)
        setShowAutoConfig(true)
        setShowYaml(true)
      }
      invalidateAll()
      toast.success(enabled ? 'Auto Deploy enabled' : 'Auto Deploy disabled')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const rotateSecretMutation = useMutation({
    mutationFn: () => resourcesApi.rotateWebhookSecret(project.name),
    onSuccess: (res) => {
      setRevealedWebhookSecret(res.webhookSecret)
      setShowAutoConfig(true)
      void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
      toast.success('New HMAC-SHA256 Webhook Secret generated. Copy it now.')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const rollbackMutation = useMutation({
    mutationFn: (target: NonNullable<typeof rollbackTarget>) =>
      target.backupId
        ? resourcesApi.rollbackProjectVersion(project.name, target.backupId, project.name)
        : resourcesApi.rollbackDeployment(target.deploymentId ?? '', project.name),
    onSuccess: (res) => {
      setRollbackTarget(null)
      invalidateAll()
      toast.success(res.message)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const copyText = (value: string, label: string) => {
    void navigator.clipboard?.writeText(value)
    toast.success(`Copied ${label}`)
  }

  if (gitLoading || !git) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }

  const runningDep: Deployment | undefined =
    git.activeDeployment ?? deployments.find((d) => d.status === 'building')
  const isDeploying =
    deployMutation.isPending ||
    migrationPreview.isPending ||
    migrationRecovery.isPending ||
    Boolean(migrationPlan) ||
    Boolean(runningDep) ||
    Boolean(git.migrationRecoveryRequired)
  const branches = branchData?.branches ?? []
  const commits = commitData?.commits ?? []
  const visibleCommits = showAllCommits ? commits : commits.slice(0, 6)
  const recentDeployments = deployments.slice(0, 5)
  const showSshKeyBox = authMode === 'ssh' || git.hasDeployKey
  const autoPanelExpanded = showAutoConfig || Boolean(revealedWebhookSecret)

  return (
    <div className="space-y-4">
      {/* Migration Approval / Recovery Gate (only when needed) */}
      {canManage && (migrationPlan || git.migrationRecoveryRequired) && (
        <Card className="border-status-warning/50">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-status-warning">
              <ShieldCheck className="h-4 w-4" />
              {migrationPlan ? 'Review Schema Migration' : 'Migration Recovery Required'}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {migrationPlan ? (
              <>
                <p className="text-xs text-muted-foreground">
                  Commit <code className="font-mono text-foreground">{migrationPlan.commitSha.slice(0, 12)}</code> includes
                  schema changes. Backups:{' '}
                  <span className="font-mono text-foreground">
                    {migrationPlan.backupTargets.map((t) => `${t.engine}/${t.database}`).join(', ')}
                  </span>
                </p>
                {migrationPlan.pending.map((item) => (
                  <div key={`${item.engine}/${item.id}`} className="rounded-lg border border-border bg-surface p-3 space-y-1.5">
                    <p className="text-xs font-medium text-foreground">
                      {item.engine} / {item.database} · {item.id}
                    </p>
                    <pre className="overflow-auto whitespace-pre-wrap text-[11px] font-mono text-muted-foreground">
                      {item.commands.map((c) => (typeof c === 'string' ? c : JSON.stringify(c, null, 2))).join('\n')}
                    </pre>
                  </div>
                ))}
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                Project is in maintenance mode. Retry recovery using its verified pre-migration backups.
              </p>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block space-y-1 text-xs text-muted-foreground">
                <span>Type &ldquo;{project.name}&rdquo; to confirm</span>
                <Input value={migrationConfirm} onChange={(e) => setMigrationConfirm(e.target.value)} placeholder={project.name} />
              </label>
              <label className="block space-y-1 text-xs text-muted-foreground">
                <span>Administrator password</span>
                <Input
                  type="password"
                  value={migrationPassword}
                  onChange={(e) => setMigrationPassword(e.target.value)}
                  autoComplete="current-password"
                />
              </label>
            </div>
            <div className="flex justify-end gap-2">
              {migrationPlan && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setMigrationPlan(null)
                    setMigrationPassword('')
                    setMigrationConfirm('')
                  }}
                >
                  Cancel
                </Button>
              )}
              <Button
                size="sm"
                disabled={
                  migrationConfirm !== project.name ||
                  !migrationPassword ||
                  migrationRecovery.isPending ||
                  deployMutation.isPending
                }
                onClick={() => {
                  const confirmation = { confirmName: migrationConfirm, password: migrationPassword }
                  setMigrationPassword('')
                  setMigrationConfirm('')
                  if (migrationPlan) {
                    deployMutation.mutate({
                      ...confirmation,
                      branch: migrationPlan.branch,
                      commitSha: migrationPlan.commitSha,
                      migrationPlanId: migrationPlan.planId,
                    })
                    setMigrationPlan(null)
                  } else {
                    migrationRecovery.mutate(confirmation)
                  }
                }}
              >
                {migrationPlan ? 'Approve & Deploy' : 'Recover Project'}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Repository Connection */}
      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-primary" />
            <CardTitle>GitHub Repository</CardTitle>
          </div>
          <div className="flex items-center gap-2">
            {git.connectionStatus === 'connected' && <Badge variant="healthy">Connected</Badge>}
            {git.connectionStatus === 'untested' && <Badge variant="warning">Untested</Badge>}
            {git.connectionStatus === 'error' && <Badge variant="danger">Error</Badge>}
            {git.connectionStatus === 'disconnected' && <Badge variant="outline">Not Connected</Badge>}
            {git.connected && (
              <Badge variant="outline" className="font-mono">
                {git.authMode === 'ssh' ? 'SSH Key' : 'HTTPS'}
              </Badge>
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-3.5">
          {canManage ? (
            <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
              <div className="md:col-span-6 space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Repository URL</label>
                <Input
                  value={repoUrl}
                  onChange={(e) => setRepoUrlDraft(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                  className="font-mono text-xs"
                />
              </div>
              <div className="md:col-span-3 space-y-1">
                <label className="text-xs font-medium text-muted-foreground">Access</label>
                <Select className="w-full" value={authMode} onChange={(e) => setAuthModeDraft(e.target.value as GitAuthMode)}>
                  <option value="public">Public (HTTPS)</option>
                  <option value="ssh">Private (SSH Key)</option>
                </Select>
              </div>
              <div className="md:col-span-3 space-y-1">
                <label className="text-xs font-medium text-muted-foreground">App Subdirectory</label>
                <Input
                  value={appPathInput}
                  onChange={(e) => setAppPathDraft(e.target.value)}
                  placeholder="."
                  className="font-mono text-xs"
                />
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <div>
                <p className="text-muted-foreground">Repository</p>
                <p className="font-mono text-foreground mt-0.5 truncate">{git.repoUrl || 'Not linked'}</p>
              </div>
              <div>
                <p className="text-muted-foreground">Branch</p>
                <p className="font-mono text-foreground mt-0.5">{git.branch}</p>
              </div>
              <div>
                <p className="text-muted-foreground">Version</p>
                <p className="font-mono text-foreground mt-0.5">{git.currentVersion}</p>
              </div>
            </div>
          )}

          {git.lastCheckError && (
            <div className="rounded-lg border border-status-danger/30 bg-status-danger/10 px-3 py-2 text-xs text-status-danger flex items-start gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{git.lastCheckError}</span>
            </div>
          )}

          {canManage && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" disabled={!repoUrl.trim() || saveGitMutation.isPending} onClick={() => saveGitMutation.mutate(true)}>
                  {saveGitMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
                  {git.connected ? 'Save & Verify' : 'Connect'}
                </Button>
                {authMode === 'ssh' && (
                  <Button size="sm" variant="outline" disabled={!repoUrl.trim() || saveGitMutation.isPending} onClick={() => saveGitMutation.mutate(false)}>
                    Save Draft
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={(!repoUrl.trim() && !git.connected) || testGitMutation.isPending}
                  onClick={() => testGitMutation.mutate()}
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', testGitMutation.isPending && 'animate-spin')} />
                  Test
                </Button>
              </div>

              {git.connected && (
                <Button size="sm" variant="ghost" className="text-muted-foreground hover:text-status-danger" disabled={disconnectMutation.isPending} onClick={() => setDisconnectOpen(true)}>
                  <Unplug className="h-3.5 w-3.5" />
                  Disconnect
                </Button>
              )}
            </div>
          )}

          {/* SSH Deploy Key — shown only when Private/SSH mode is selected or a key already exists */}
          {canManage && showSshKeyBox && (
            <div className="rounded-lg border border-border bg-surface p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-foreground flex items-center gap-1.5">
                  <KeyRound className="h-3.5 w-3.5 text-status-info" />
                  SSH Deploy Key (Ed25519)
                </span>
                <div className="flex items-center gap-1.5">
                  {git.deployPublicKey && (
                    <Button size="sm" variant="outline" onClick={() => copyText(git.deployPublicKey!, 'SSH Deploy Public Key')}>
                      <Copy className="h-3.5 w-3.5" />
                      Copy Key
                    </Button>
                  )}
                  <Button size="sm" variant="outline" disabled={generateKeyMutation.isPending} onClick={() => generateKeyMutation.mutate()}>
                    {git.hasDeployKey ? 'Rotate' : 'Generate Key'}
                  </Button>
                  {git.hasDeployKey && (
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      disabled={deleteKeyMutation.isPending || (git.connected && git.authMode === 'ssh')}
                      title="Delete SSH Deploy Key"
                      onClick={() => setDeleteKeyOpen(true)}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-status-danger" />
                    </Button>
                  )}
                </div>
              </div>
              {git.deployPublicKey ? (
                <div className="space-y-1">
                  <div className="rounded border border-border bg-[#070709] px-2.5 py-1.5 font-mono text-[11px] text-zinc-300 break-all">
                    {git.deployPublicKey}
                  </div>
                  {git.deployKeyFingerprint && (
                    <p className="font-mono text-[11px] text-muted-foreground">
                      Add to GitHub → Settings → Deploy keys · {git.deployKeyFingerprint}
                    </p>
                  )}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Generate a project-isolated read-only key and add it to GitHub → Settings → Deploy keys.
                </p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Branch, Commits & Auto Deploy */}
      {git.connected && (
        <Card>
          <CardHeader className="flex-wrap">
            <div className="flex items-center gap-2">
              <GitCommitHorizontal className="h-4 w-4 text-primary" />
              <CardTitle>Deploy &amp; Automation</CardTitle>
              <Badge variant="outline" className="font-mono">{git.currentVersion}</Badge>
              {git.latestCommit && (
                <Badge variant={git.updateAvailable ? 'warning' : 'healthy'}>
                  {git.updateAvailable ? 'Update Available' : 'Up to Date'}
                </Badge>
              )}
            </div>
            {canManage && (
              <Button size="sm" disabled={isDeploying} onClick={() => migrationPreview.mutate({ branch: git.branch })}>
                {isDeploying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                {isDeploying ? 'Deploying...' : `Deploy ${git.branch}`}
              </Button>
            )}
          </CardHeader>

          <CardContent className="space-y-4">
            {/* Compact branch selector & deployed/latest comparison */}
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <div className="flex flex-wrap items-center gap-2">
                {canManage && branches.length > 0 ? (
                  <Select
                    value={git.branch}
                    disabled={switchBranchMutation.isPending || isDeploying}
                    onChange={(e) => switchBranchMutation.mutate(e.target.value)}
                    className="w-48"
                  >
                    {branches.map((b) => (
                      <option key={b.name} value={b.name}>
                        {b.name} ({b.shortSha}){b.isDefault ? ' · default' : ''}
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Input
                    value={branchInput}
                    disabled={!canManage || isDeploying}
                    onChange={(e) => setBranchDraft(e.target.value)}
                    className="font-mono text-xs w-44"
                  />
                )}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={branchesFetching || commitsFetching}
                  onClick={() => {
                    void refetchBranches()
                    void refetchCommits()
                    void qc.invalidateQueries({ queryKey: ['project-git', project.name] })
                  }}
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', (branchesFetching || commitsFetching) && 'animate-spin')} />
                  Refresh
                </Button>
                {git.compareUrl && (
                  <Button size="sm" variant="ghost" asChild>
                    <a href={git.compareUrl} target="_blank" rel="noopener noreferrer">
                      Diff <ExternalLink className="h-3 w-3" />
                    </a>
                  </Button>
                )}
              </div>

              {git.deployedCommit && (
                <span className="font-mono text-xs text-muted-foreground">
                  Live: <span className="text-foreground">{git.deployedCommit.shortSha}</span>
                  {git.deployedCommit.deployedAt ? ` · ${formatRelativeTime(git.deployedCommit.deployedAt)}` : ''}
                </span>
              )}
            </div>

            {/* Live progress bar & streaming logs during build */}
            {runningDep && (
              <div className="rounded-lg border border-status-info/40 bg-status-info/10 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="flex items-center gap-2 font-medium text-status-info">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {PHASE_LABELS[runningDep.phase ?? 'building'] ?? runningDep.phase}
                  </span>
                  <span className="font-mono text-muted-foreground">{formatDuration(runningDep.durationSeconds)}</span>
                </div>
                {runningDep.logs.length > 0 && (
                  <div className="rounded border border-border bg-[#070709] p-2.5 font-mono text-[11px] text-zinc-300 max-h-40 overflow-auto space-y-0.5">
                    {runningDep.logs.slice(-15).map((ln, idx) => (
                      <div key={idx} className="whitespace-pre-wrap break-all">{ln}</div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Recent Commits (compact) */}
            {commits.length > 0 && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span className="font-medium">Recent Commits</span>
                  {commits.length > 6 && (
                    <button
                      type="button"
                      onClick={() => setShowAllCommits((v) => !v)}
                      className="text-primary hover:underline cursor-pointer"
                    >
                      {showAllCommits ? 'Show less' : `Show all (${commits.length})`}
                    </button>
                  )}
                </div>
                <div className="rounded-lg border border-border overflow-hidden divide-y divide-border">
                  {visibleCommits.map((c) => (
                    <div
                      key={c.sha}
                      className="flex items-center justify-between gap-3 px-3 py-2 text-xs hover:bg-accent/40 transition-colors"
                    >
                      <div className="min-w-0 flex-1 flex items-center gap-2">
                        <span className="font-mono font-semibold text-foreground shrink-0">{c.shortSha}</span>
                        {c.isDeployed && <Badge variant="healthy" className="text-[10px]">LIVE</Badge>}
                        <span className="text-foreground truncate">{c.message}</span>
                        <span className="hidden sm:inline font-mono text-[11px] text-muted-foreground shrink-0">
                          · {c.committedAt ? formatRelativeTime(c.committedAt) : c.author}
                        </span>
                      </div>
                      {canManage && (
                        <Button
                          size="sm"
                          variant={c.isDeployed ? 'ghost' : 'outline'}
                          className="h-7 px-2.5 text-xs shrink-0"
                          disabled={isDeploying}
                          onClick={() => migrationPreview.mutate({ branch: git.branch, commitSha: c.sha })}
                        >
                          {c.isDeployed ? 'Redeploy' : 'Deploy'}
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Compact Auto-Deploy Disclosure Strip */}
            {canManage && (
              <div className="rounded-lg border border-border bg-surface p-3 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs">
                    <Webhook className="h-3.5 w-3.5 text-muted-foreground" />
                    <span className="font-medium text-foreground">Auto Deploy on Push</span>
                    <Badge variant={git.autoDeploy ? 'healthy' : 'outline'} className="text-[10px]">
                      {git.autoDeploy ? 'ON' : 'OFF'}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs"
                      onClick={() => setShowAutoConfig((v) => !v)}
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                      {autoPanelExpanded ? 'Hide Setup' : 'Webhook Setup'}
                    </Button>
                    <Button
                      size="sm"
                      variant={git.autoDeploy ? 'outline' : 'default'}
                      className="h-7 px-2.5 text-xs"
                      disabled={autoDeployMutation.isPending}
                      onClick={() => autoDeployMutation.mutate(!git.autoDeploy)}
                    >
                      {git.autoDeploy ? 'Disable' : 'Enable'}
                    </Button>
                  </div>
                </div>

                {autoPanelExpanded && (
                  <div className="space-y-3 border-t border-border pt-3 text-xs">
                    {revealedWebhookSecret && (
                      <div className="rounded-md border border-status-warning/40 bg-status-warning/10 p-2.5 space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-status-warning">
                            Save `GYULAB_WEBHOOK_SECRET` now (shown once)
                          </span>
                          <Button size="sm" variant="outline" onClick={() => copyText(revealedWebhookSecret, 'GYULAB_WEBHOOK_SECRET')}>
                            <Copy className="h-3 w-3" />
                            Copy
                          </Button>
                        </div>
                        <div className="rounded border border-border bg-[#070709] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 break-all">
                          {revealedWebhookSecret}
                        </div>
                      </div>
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                      <div className="rounded border border-border bg-background px-3 py-2 flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-[10px] uppercase tracking-wider text-muted-foreground">Webhook URL</p>
                          <code className="font-mono text-[11px] text-foreground truncate block">{git.webhookUrl}</code>
                        </div>
                        <Button size="icon-sm" variant="ghost" onClick={() => copyText(git.webhookUrl, 'Webhook URL')}>
                          <Copy className="h-3.5 w-3.5" />
                        </Button>
                      </div>

                      <div className="rounded border border-border bg-background px-3 py-2 flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-[10px] uppercase tracking-wider text-muted-foreground">HMAC Secret</p>
                          <code className="font-mono text-[11px] text-foreground">
                            {git.hasWebhookSecret ? git.webhookSecretMasked : 'Not generated'}
                          </code>
                        </div>
                        <div className="flex items-center gap-1">
                          {git.rootCaCert && (
                            <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => copyText(git.rootCaCert, 'Root CA')}>
                              CA
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-7 px-2 text-xs"
                            disabled={rotateSecretMutation.isPending}
                            onClick={() => rotateSecretMutation.mutate()}
                          >
                            {git.hasWebhookSecret ? 'Rotate' : 'Generate'}
                          </Button>
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setShowYaml((v) => !v)}
                        className="inline-flex items-center gap-1.5 text-xs font-medium text-primary hover:underline cursor-pointer"
                      >
                        <FileCode2 className="h-3.5 w-3.5" />
                        <span>{showYaml ? 'Hide' : 'Show'} GitHub Actions YAML</span>
                        {showYaml ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                      </button>
                      <Button size="sm" variant="outline" className="h-7 px-2.5 text-xs" onClick={() => copyText(git.workflowYaml, 'Workflow YAML')}>
                        <Copy className="h-3 w-3" />
                        Copy YAML
                      </Button>
                    </div>

                    {showYaml && (
                      <pre className="rounded border border-border bg-[#070709] p-3 font-mono text-[11px] text-zinc-300 overflow-x-auto max-h-64">
                        {git.workflowYaml}
                      </pre>
                    )}
                  </div>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Recent Deployments (compact — top 5 with inline rollback, full history on Deployments page) */}
      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex items-center gap-2">
            <CardTitle>Recent Deployments</CardTitle>
            <Badge variant="outline" className="font-mono">{deployments.length}</Badge>
          </div>
          <Link to="/deployments" className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
            Full history
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </CardHeader>
        <CardContent className="space-y-2">
          {recentDeployments.length === 0 ? (
            <p className="text-xs text-muted-foreground">No deployments recorded for this project yet.</p>
          ) : (
            <div className="rounded-lg border border-border divide-y divide-border overflow-hidden">
              {recentDeployments.map((dep) => {
                const expanded = expandedDeployId === dep.id
                const trig = triggerLabel(dep.trigger)
                return (
                  <div key={dep.id} className="bg-surface/40">
                    <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-foreground">{dep.version}</span>
                          {dep.isCurrent && <Badge variant="healthy" className="text-[10px]">LIVE</Badge>}
                          <StatusIndicator status={dep.status} />
                          <Badge variant={trig.variant} className="text-[10px]">{trig.label}</Badge>
                          <span className="font-mono text-muted-foreground">{dep.commitSha}</span>
                          <span className="text-muted-foreground truncate max-w-xs">{dep.commitMessage}</span>
                        </div>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          {dep.branch} · {formatDuration(dep.durationSeconds)} · {dep.triggeredBy} · {formatRelativeTime(dep.startedAt)}
                        </p>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        {canManage && dep.canRollback && (
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-7 px-2.5 text-xs"
                            disabled={isDeploying || rollbackMutation.isPending}
                            onClick={() =>
                              setRollbackTarget({
                                backupId: dep.rollbackBackupId || undefined,
                                deploymentId: dep.id,
                                version: dep.version,
                                commitSha: dep.commitSha,
                              })
                            }
                          >
                            <RotateCcw className="h-3 w-3" />
                            Rollback
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 px-2 text-xs"
                          onClick={() => setExpandedDeployId(expanded ? null : dep.id)}
                        >
                          {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                          Logs
                        </Button>
                      </div>
                    </div>

                    {dep.errorSummary && (
                      <div className="mx-3.5 mb-2.5 rounded border border-status-danger/30 bg-status-danger/10 px-2.5 py-1.5 text-xs text-status-danger">
                        {dep.errorSummary}
                      </div>
                    )}

                    {expanded && (
                      <div className="mx-3.5 mb-3 rounded border border-border bg-[#070709] p-2.5 font-mono text-[11px] text-zinc-300 space-y-0.5 max-h-56 overflow-auto">
                        {dep.logs.length === 0 ? (
                          <div className="text-zinc-500">No logs captured for this deployment.</div>
                        ) : (
                          dep.logs.map((line, idx) => (
                            <div key={idx} className="whitespace-pre-wrap break-all">{line}</div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Disconnect Confirmation */}
      <ConfirmActionDialog
        open={disconnectOpen}
        onOpenChange={setDisconnectOpen}
        title="Disconnect GitHub Repository"
        targetResource={`${project.name} (${git.repoFullName || git.repoUrl})`}
        impactDescription="Unlinks the repository, disables Auto Deploy, and clears the webhook secret. Running containers, databases, and rollback snapshots stay intact."
        variant="warning"
        confirmPhrase={project.name}
        confirmLabel="Disconnect Repository"
        isPending={disconnectMutation.isPending}
        onConfirm={async () => {
          await disconnectMutation.mutateAsync()
        }}
      />

      {/* Delete Deploy Key Confirmation */}
      <ConfirmActionDialog
        open={deleteKeyOpen}
        onOpenChange={setDeleteKeyOpen}
        title="Delete Project SSH Deploy Key"
        targetResource={`${project.name} SSH Deploy Key`}
        impactDescription="Permanently deletes this project's isolated Ed25519 SSH keypair from the server."
        variant="warning"
        confirmLabel="Delete Key"
        isPending={deleteKeyMutation.isPending}
        onConfirm={async () => {
          await deleteKeyMutation.mutateAsync()
        }}
      />

      {/* Version Rollback Confirmation */}
      <ConfirmActionDialog
        open={Boolean(rollbackTarget)}
        onOpenChange={(o) => !o && setRollbackTarget(null)}
        title="Confirm Version Rollback"
        targetResource={
          rollbackTarget ? `${project.name} → ${rollbackTarget.version} (${rollbackTarget.commitSha})` : ''
        }
        impactDescription="Restores the verified Docker image and source files for this version, then runs health checks. Databases and .env are preserved."
        backupStatus="Current release is snapshotted automatically before switching"
        variant="warning"
        confirmPhrase={project.name}
        confirmLabel={`Rollback to ${rollbackTarget?.version ?? ''}`}
        isPending={rollbackMutation.isPending}
        onConfirm={async () => {
          if (rollbackTarget) await rollbackMutation.mutateAsync(rollbackTarget)
        }}
      />
    </div>
  )
}
