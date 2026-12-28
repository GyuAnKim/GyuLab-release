import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Cloud,
  Database,
  ExternalLink,
  FolderOpen,
  GitBranch,
  Globe,
  GraduationCap,
  KeyRound,
  Layers,
  Loader2,
  Lock,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Rocket,
  RotateCcw,
  Server,
  ShieldCheck,
  Square,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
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
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import {
  ACCESS_LABELS,
  applyDatabaseMode,
  applyTarget,
  describeDatabase,
  draftFromProfile,
  emptyDraft,
  ENVIRONMENT_LABELS,
  ENVIRONMENT_PREFIX,
  isExternalTarget,
  type ProfileDraft,
  RUNTIME_LABELS,
  suggestInternalEnvName,
  TARGET_HINTS,
  TARGET_LABELS,
  toPayload,
  validateDraft,
} from '@/features/projects/profile-form'
import { formatRelativeTime } from '@/lib/utils'
import { siteConfig } from '@/lib/site-config'
import type { ExposureProvider, Project, ShareAccessMode, ShareDuration } from '@/types/domain'
import type { DeploymentProfile, ProfileAction, ProfileOptions, ProfileStatus } from '@/types/profiles'

const STATUS_BADGE: Record<ProfileStatus, { label: string; variant: 'healthy' | 'info' | 'danger' | 'outline' }> = {
  running: { label: 'Running', variant: 'healthy' },
  deploying: { label: 'Deploying', variant: 'info' },
  failed: { label: 'Failed', variant: 'danger' },
  stopped: { label: 'Stopped', variant: 'outline' },
  not_deployed: { label: 'Not deployed', variant: 'outline' },
}

const DURATION_OPTIONS: { value: ShareDuration; label: string }[] = [
  { value: 'always', label: 'Always (no expiry)' },
  { value: '24h', label: '24 hours' },
  { value: '7d', label: '7 days' },
  { value: '30d', label: '30 days' },
  { value: '1h', label: '1 hour' },
]

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5 text-xs font-medium text-muted-foreground">
      <span>{label}</span>
      {children}
      {hint && <span className="block font-normal text-[11px] leading-snug text-muted-foreground/80">{hint}</span>}
    </label>
  )
}

export function ProjectProfilesTab({ project }: { project: Project }) {
  const qc = useQueryClient()
  const canManage = usePermission('deployments:manage')
  const queryKey = ['project-profiles', project.name]
  const [dialog, setDialog] = useState<{ mode: 'create' } | { mode: 'edit'; id: string } | null>(null)
  const [envProfileId, setEnvProfileId] = useState<string | null>(null)
  const [deleteProfile, setDeleteProfile] = useState<DeploymentProfile | null>(null)
  const [provisionProfile, setProvisionProfile] = useState<DeploymentProfile | null>(null)
  const [approvalProfile, setApprovalProfile] = useState<DeploymentProfile | null>(null)
  const [visibilityProfile, setVisibilityProfile] = useState<DeploymentProfile | null>(null)
  const [externalDeployProfile, setExternalDeployProfile] = useState<DeploymentProfile | null>(null)
  const [externalLogsProfile, setExternalLogsProfile] = useState<DeploymentProfile | null>(null)
  const [externalReleasesProfile, setExternalReleasesProfile] = useState<DeploymentProfile | null>(null)
  const [busyAction, setBusyAction] = useState<string | null>(null)

  const { data, isLoading, error } = useQuery({
    queryKey,
    queryFn: () => resourcesApi.listProjectProfiles(project.name),
  })

  const { data: externalServers = [] } = useQuery({
    queryKey: ['external-servers'],
    queryFn: resourcesApi.listExternalServers,
    enabled: canManage,
  })

  const refreshAll = () => {
    void qc.invalidateQueries({ queryKey })
    void qc.invalidateQueries({ queryKey: ['projects'] })
    void qc.invalidateQueries({ queryKey: ['projects', project.name] })
    void qc.invalidateQueries({ queryKey: ['deployments'] })
    void qc.invalidateQueries({ queryKey: ['overview'] })
  }
  const fail = (err: Error) => toast.error(err.message)

  const deleteMutation = useMutation({
    mutationFn: (profile: DeploymentProfile) => resourcesApi.deleteProjectProfile(project.name, profile.id, profile.name),
    onSuccess: (res) => {
      refreshAll()
      setDeleteProfile(null)
      toast.success(res.message)
    },
    onError: fail,
  })

  const actionMutation = useMutation({
    mutationFn: ({ profileId, action }: { profileId: string; action: ProfileAction }) =>
      resourcesApi.performProfileAction(project.name, profileId, { action }),
    onMutate: ({ profileId, action }) => setBusyAction(`${profileId}:${action}`),
    onSuccess: (res) => {
      refreshAll()
      toast.success(res.message)
    },
    onError: fail,
    onSettled: () => setBusyAction(null),
  })

  const externalActionMutation = useMutation({
    mutationFn: ({ profileId, action }: { profileId: string; action: 'start' | 'stop' | 'restart' }) =>
      resourcesApi.performExternalAction(project.name, profileId, action),
    onMutate: ({ profileId, action }) => setBusyAction(`ext:${profileId}:${action}`),
    onSuccess: (res) => {
      refreshAll()
      toast.success(res.message)
    },
    onError: fail,
    onSettled: () => setBusyAction(null),
  })

  if (isLoading) return <Skeleton className="h-48 w-full" />
  if (error || !data) {
    return <p className="text-sm text-status-danger">{(error as Error | null)?.message ?? 'Unable to load deployment profiles'}</p>
  }

  const { profiles, options } = data
  const editing = dialog?.mode === 'edit' ? profiles.find((p) => p.id === dialog.id) : undefined
  const envProfile = profiles.find((p) => p.id === envProfileId)

  const handleLifecycleAction = (profile: DeploymentProfile, action: ProfileAction) => {
    if (action === 'redeploy' && profile.requiresApproval) {
      setApprovalProfile(profile)
      return
    }
    actionMutation.mutate({ profileId: profile.id, action })
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-foreground">Deployment Profiles &amp; Environments</h3>
          <p className="text-xs text-muted-foreground mt-0.5">
            Run isolated Dev / Staging / Production environments simultaneously with independent containers, databases, and Private / Public exposure.
          </p>
        </div>
        {canManage && (
          <Button size="sm" onClick={() => setDialog({ mode: 'create' })} disabled={profiles.length >= options.maxProfiles}>
            <Plus className="h-3.5 w-3.5" />
            New Profile
          </Button>
        )}
      </div>

      {profiles.length === 0 ? (
        <EmptyState icon={<Layers className="h-5 w-5" />} title="No profiles" description="Create a profile to describe a deployment target." />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {profiles.map((profile) => (
            <ProfileCard
              key={profile.id}
              profile={profile}
              canManage={canManage}
              busyAction={busyAction}
              onEdit={() => setDialog({ mode: 'edit', id: profile.id })}
              onEnv={() => setEnvProfileId(profile.id)}
              onDelete={() => setDeleteProfile(profile)}
              onProvision={() => setProvisionProfile(profile)}
              onAction={(action) => handleLifecycleAction(profile, action)}
              onVisibility={() => setVisibilityProfile(profile)}
              onExternalDeploy={() => setExternalDeployProfile(profile)}
              onExternalAction={(action) => externalActionMutation.mutate({ profileId: profile.id, action })}
              onExternalLogs={() => setExternalLogsProfile(profile)}
              onExternalReleases={() => setExternalReleasesProfile(profile)}
              serverName={externalServers.find((s) => s.id === profile.targetRef)?.name}
            />
          ))}
        </div>
      )}

      {dialog && (
        <ProfileDialog
          key={editing?.id ?? 'new'}
          project={project}
          options={options}
          profile={editing}
          externalServers={externalServers}
          onClose={() => setDialog(null)}
          onSaved={refreshAll}
        />
      )}
      {externalDeployProfile && (
        <ExternalDeployDialog
          project={project}
          profile={externalDeployProfile}
          onClose={() => setExternalDeployProfile(null)}
          onDeployed={refreshAll}
        />
      )}
      {externalLogsProfile && (
        <ExternalLogsDialog
          project={project}
          profile={externalLogsProfile}
          onClose={() => setExternalLogsProfile(null)}
        />
      )}
      {externalReleasesProfile && (
        <ExternalReleasesDialog
          project={project}
          profile={externalReleasesProfile}
          onClose={() => setExternalReleasesProfile(null)}
          onRolledBack={refreshAll}
        />
      )}
      {envProfile && (
        <EnvVarsDialog project={project} profile={envProfile} options={options} canManage={canManage} onClose={() => setEnvProfileId(null)} onChanged={refreshAll} />
      )}
      {provisionProfile && (
        <ProvisionDialog
          project={project}
          profile={provisionProfile}
          onClose={() => setProvisionProfile(null)}
          onProvisioned={refreshAll}
        />
      )}
      {approvalProfile && (
        <ApprovalDeployDialog
          project={project}
          profile={approvalProfile}
          onClose={() => setApprovalProfile(null)}
          onDeployed={refreshAll}
        />
      )}
      {visibilityProfile && (
        <ProfileVisibilityDialog
          project={project}
          profile={visibilityProfile}
          onClose={() => setVisibilityProfile(null)}
          onUpdated={refreshAll}
        />
      )}
      {deleteProfile && (
        <ConfirmActionDialog
          open
          onOpenChange={(open) => !open && setDeleteProfile(null)}
          title="Delete Deployment Profile"
          targetResource={deleteProfile.name}
          impactDescription="The profile configuration and its environment variables are removed permanently. Deployed resources are not touched."
          confirmPhrase={deleteProfile.name}
          confirmLabel="Delete Profile"
          isPending={deleteMutation.isPending}
          onConfirm={() => deleteMutation.mutateAsync(deleteProfile).then(() => undefined, () => undefined)}
        />
      )}
    </div>
  )
}

function ProfileCard({
  profile,
  canManage,
  busyAction,
  onEdit,
  onEnv,
  onDelete,
  onProvision,
  onAction,
  onVisibility,
  onExternalDeploy,
  onExternalAction,
  onExternalLogs,
  onExternalReleases,
  serverName,
}: {
  profile: DeploymentProfile
  canManage: boolean
  busyAction: string | null
  onEdit: () => void
  onEnv: () => void
  onDelete: () => void
  onProvision: () => void
  onAction: (action: ProfileAction) => void
  onVisibility: () => void
  onExternalDeploy: () => void
  onExternalAction: (action: 'start' | 'stop' | 'restart') => void
  onExternalLogs: () => void
  onExternalReleases: () => void
  serverName?: string
}) {
  const status = STATUS_BADGE[profile.status] ?? STATUS_BADGE.not_deployed
  const external = isExternalTarget(profile.targetType)
  const hasInternalRuntime = !external && (profile.isDefault || Boolean(profile.runtimeProject))
  const isBusy = Boolean(busyAction?.includes(profile.id))

  return (
    <Card className="transition-colors hover:border-border-strong">
      <CardContent className="space-y-4">
        {/* Header */}
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h4 className="text-sm font-semibold text-foreground truncate">{profile.name}</h4>
              {profile.isDefault && <Badge variant="primary">Default</Badge>}
              {profile.requiresApproval && (
                <span
                  className="inline-flex items-center gap-1 rounded-md border border-status-warning/30 bg-status-warning/10 px-1.5 py-0.5 text-[10px] font-medium text-status-warning"
                  title="Administrator password & confirmation required before redeploying"
                >
                  <ShieldCheck className="h-3 w-3" />
                  Approval
                </span>
              )}
              {profile.runtimeProject && (
                <Link to={`/projects/${encodeURIComponent(profile.runtimeProject.name)}`}>
                  <Badge variant="healthy" className="hover:opacity-80">
                    <Server className="h-3 w-3" />
                    {profile.runtimeProject.name}
                  </Badge>
                </Link>
              )}
            </div>
            <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted-foreground">
              <span className="font-medium text-foreground/85">{TARGET_LABELS[profile.targetType]}</span>
              <span>·</span>
              <span>{ENVIRONMENT_LABELS[profile.environment]}</span>
              <span>·</span>
              <span>{RUNTIME_LABELS[profile.runtime]}</span>
              <span>·</span>
              <span className="inline-flex items-center gap-1">
                <Lock className="h-3 w-3" />
                {ACCESS_LABELS[profile.accessMode]}
              </span>
              {profile.currentVersion && (
                <>
                  <span>·</span>
                  <span className="font-mono text-[11px]">{profile.currentVersion}</span>
                </>
              )}
              {profile.deployedAt && (
                <>
                  <span>·</span>
                  <span>{formatRelativeTime(profile.deployedAt)}</span>
                </>
              )}
            </p>
            {profile.description && (
              <p className="text-xs text-muted-foreground/90">{profile.description}</p>
            )}
          </div>
          <Badge variant={status.variant} className="shrink-0">{status.label}</Badge>
        </div>

        {/* Details Grid */}
        <div className="grid gap-2.5 sm:grid-cols-2">
          <div className="rounded-lg border border-border/80 bg-surface px-3 py-2.5 min-w-0 sm:col-span-2">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              <Globe className="h-3 w-3" />
              Domain
            </p>
            {profile.publicUrl ? (
              <div className="mt-1 flex flex-wrap items-center justify-between gap-2 min-w-0">
                <a
                  href={profile.publicUrl}
                  target="_blank"
                  rel="noreferrer"
                  title={profile.publicUrl}
                  className="inline-flex items-center gap-1.5 font-mono text-xs text-primary hover:underline min-w-0 max-w-full"
                >
                  <span className="truncate">{profile.publicUrl}</span>
                  <ExternalLink className="h-3 w-3 shrink-0" />
                </a>
                <span className="font-mono text-[11px] text-muted-foreground truncate">
                  {profile.publicProvider === 'cloudflare-tunnel' ? 'Cloudflare Tunnel' : 'Tailscale Funnel'} · {profile.domain}
                </span>
              </div>
            ) : (
              <p className="mt-1 font-mono text-xs text-foreground truncate" title={profile.domain || undefined}>
                {profile.domain || '—'}
              </p>
            )}
          </div>

          <div className="rounded-lg border border-border/80 bg-surface px-3 py-2.5 min-w-0">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              <GitBranch className="h-3 w-3" />
              Source
            </p>
            <p className="mt-1 font-mono text-xs text-foreground truncate" title={profile.repoUrl || undefined}>
              {profile.repoUrl ? `${profile.repoUrl.replace('https://github.com/', '')} @ ${profile.branch}` : 'Not connected'}
            </p>
          </div>

          <div className="rounded-lg border border-border/80 bg-surface px-3 py-2.5 min-w-0">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              <Database className="h-3 w-3" />
              Database
            </p>
            <p className="mt-1 text-xs text-foreground truncate">{describeDatabase(profile.database)}</p>
          </div>

          <div className="rounded-lg border border-border/80 bg-surface px-3 py-2.5 min-w-0 sm:col-span-2">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              <FolderOpen className="h-3 w-3" />
              {external ? 'Publish & Deploy Directory' : 'Runtime Hosting'}
            </p>
            <p className="mt-1 font-mono text-xs text-foreground truncate">
              {external
                ? profile.appPath && profile.appPath !== '.'
                  ? `${profile.appPath} → ${profile.deployDir || '—'}`
                  : profile.deployDir || '—'
                : profile.runtimeProject
                  ? `Isolated (${profile.runtimeProject.name})`
                  : 'Managed by GyuLab'}
            </p>
          </div>
        </div>

        {/* Unified Action Bar */}
        {canManage && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {external && profile.targetRef && (
                <>
                  <Button size="sm" className="h-8 text-xs" disabled={isBusy} onClick={onExternalDeploy}>
                    <Rocket className="h-3.5 w-3.5" />
                    Deploy{serverName ? ` → ${serverName}` : ''}
                  </Button>
                  {profile.targetType === 'personal_cloud' && (
                    <>
                      <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onExternalAction('restart')}>
                        <RotateCcw className="h-3.5 w-3.5" />
                        Restart
                      </Button>
                      <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onExternalAction(profile.status === 'running' ? 'stop' : 'start')}>
                        {profile.status === 'running' ? <Square className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                        {profile.status === 'running' ? 'Stop' : 'Start'}
                      </Button>
                    </>
                  )}
                  <Button variant="outline" size="sm" className="h-8 text-xs" onClick={onExternalLogs}>
                    Logs
                  </Button>
                  <Button variant="outline" size="sm" className="h-8 text-xs" onClick={onExternalReleases}>
                    Releases
                  </Button>
                </>
              )}
              {profile.provisionable && (
                <Button size="sm" className="h-8 text-xs" onClick={onProvision}>
                  <Rocket className="h-3.5 w-3.5" />
                  Provision Environment
                </Button>
              )}
              {hasInternalRuntime && (
                <>
                  {profile.status === 'running' ? (
                    <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onAction('stop')}>
                      {busyAction === `${profile.id}:stop` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5" />}
                      Stop
                    </Button>
                  ) : (
                    <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onAction('start')}>
                      {busyAction === `${profile.id}:start` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                      Start
                    </Button>
                  )}
                  <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onAction('restart')}>
                    {busyAction === `${profile.id}:restart` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
                    Restart
                  </Button>
                  <Button variant="secondary" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={() => onAction('redeploy')}>
                    {busyAction === `${profile.id}:redeploy` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                    Redeploy
                  </Button>
                  <Button variant="outline" size="sm" className="h-8 text-xs" disabled={isBusy} onClick={onVisibility}>
                    <Cloud className="h-3.5 w-3.5" />
                    {profile.targetType === 'gyulab_public' ? 'Tunnel' : 'Expose'}
                  </Button>
                </>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              <Button variant="ghost" size="sm" className="h-8 text-xs" onClick={onEnv}>
                <KeyRound className="h-3.5 w-3.5" />
                Variables{profile.envVars.length > 0 ? ` (${profile.envVars.length})` : ''}
              </Button>
              <Button variant="outline" size="sm" className="h-8 text-xs" onClick={onEdit}>
                <Pencil className="h-3.5 w-3.5" />
                Edit
              </Button>
              {!profile.isDefault && !profile.runtimeProject && (
                <Button variant="destructive" size="icon-sm" onClick={onDelete} aria-label={`Delete profile ${profile.name}`}>
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

function ProvisionDialog({
  project,
  profile,
  onClose,
  onProvisioned,
}: {
  project: Project
  profile: DeploymentProfile
  onClose: () => void
  onProvisioned: () => void
}) {
  const isPublic = profile.targetType === 'gyulab_public'
  const [slug, setSlug] = useState('')
  const [enablePublic, setEnablePublic] = useState(isPublic)
  const [provider, setProvider] = useState<ExposureProvider>('cloudflare-tunnel')
  const [expiresIn, setExpiresIn] = useState<ShareDuration>('always')
  const [accessMode, setAccessMode] = useState<ShareAccessMode>(
    profile.accessMode === 'invite_only' ? 'invite_only' : 'public',
  )

  const provision = useMutation({
    mutationFn: () =>
      resourcesApi.provisionProjectProfile(project.name, profile.id, {
        ...(slug.trim() ? { slug: slug.trim().toLowerCase() } : {}),
        ...(isPublic && enablePublic ? { provider, expiresIn, accessMode } : {}),
      }),
    onSuccess: (res) => {
      onProvisioned()
      toast.success(res.message)
      onClose()
    },
    onError: (err: Error) => toast.error(err.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Provision Isolated Environment</DialogTitle>
          <DialogDescription>
            Creates a dedicated container, port, Nginx HTTPS vhost, and isolated databases for <strong>{profile.name}</strong> ({ENVIRONMENT_LABELS[profile.environment]}), running alongside <strong>{project.name}</strong>.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <Field
            label="Environment prefix (optional)"
            hint={`Defaults to "${ENVIRONMENT_PREFIX[profile.environment]}". Creates ${suggestInternalEnvName(project.name, profile.environment, slug)}.${siteConfig.internalDomain}`}
          >
            <Input className="font-mono" value={slug} onChange={(e) => setSlug(e.target.value)} placeholder={ENVIRONMENT_PREFIX[profile.environment]} maxLength={16} />
          </Field>

          {profile.database.mode === 'isolated' && profile.database.engines.length > 0 && (
            <div className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground">
              Will also provision isolated database(s): <span className="font-mono text-foreground">{profile.database.engines.join(', ')}</span>
            </div>
          )}

          {isPublic && (
            <div className="space-y-3 rounded-lg border border-border bg-surface p-3">
              <label className="flex items-center gap-2 text-xs font-medium text-foreground cursor-pointer">
                <input type="checkbox" checked={enablePublic} onChange={(e) => setEnablePublic(e.target.checked)} />
                Expose publicly immediately after provisioning
              </label>
              {enablePublic && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Provider">
                    <Select className="w-full" value={provider} onChange={(e) => setProvider(e.target.value as ExposureProvider)}>
                      <option value="cloudflare-tunnel">Cloudflare Tunnel</option>
                      <option value="tailscale-funnel">Tailscale Funnel</option>
                    </Select>
                  </Field>
                  <Field label="Access mode">
                    <Select className="w-full" value={accessMode} onChange={(e) => setAccessMode(e.target.value as ShareAccessMode)}>
                      <option value="public">Open Public</option>
                      <option value="invite_only">Invite-Only</option>
                    </Select>
                  </Field>
                  <div className="sm:col-span-2">
                    <Field label="Duration">
                      <Select className="w-full" value={expiresIn} onChange={(e) => setExpiresIn(e.target.value as ShareDuration)}>
                        {DURATION_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </Select>
                    </Field>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={provision.isPending}>Cancel</Button>
          <Button onClick={() => provision.mutate()} disabled={provision.isPending}>
            {provision.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Provision Environment
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ApprovalDeployDialog({
  project,
  profile,
  onClose,
  onDeployed,
}: {
  project: Project
  profile: DeploymentProfile
  onClose: () => void
  onDeployed: () => void
}) {
  const [confirmName, setConfirmName] = useState('')
  const [password, setPassword] = useState('')
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const deploy = useMutation({
    mutationFn: () =>
      resourcesApi.performProfileAction(project.name, profile.id, {
        action: 'redeploy',
        confirmName: confirmName.trim(),
        password,
      }),
    onSuccess: (res) => {
      onDeployed()
      toast.success(res.message)
      onClose()
    },
    onError: (err: Error) => setErrorMsg(err.message),
  })

  const canSubmit = confirmName.trim() === profile.name && password.length > 0 && !deploy.isPending

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-status-warning shrink-0" />
            <DialogTitle>Administrator Deployment Approval</DialogTitle>
          </div>
          <DialogDescription>
            <strong>{profile.name}</strong> requires explicit administrator approval before redeploying{' '}
            <span className="font-mono text-foreground">{profile.runtimeProject?.name ?? project.name}</span>.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault()
            if (canSubmit) {
              setErrorMsg(null)
              deploy.mutate()
            }
          }}
        >
          <Field label={`Type "${profile.name}" to confirm`}>
            <Input
              className="font-mono"
              value={confirmName}
              onChange={(e) => setConfirmName(e.target.value)}
              placeholder={profile.name}
              autoComplete="off"
              autoFocus
            />
          </Field>
          <Field label="Administrator password">
            <Input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Re-enter your password"
              autoComplete="current-password"
            />
          </Field>
          {errorMsg && <p role="alert" className="text-xs text-status-danger">{errorMsg}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={deploy.isPending}>Cancel</Button>
            <Button type="submit" disabled={!canSubmit}>
              {deploy.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Approve &amp; Redeploy
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function ProfileVisibilityDialog({
  project,
  profile,
  onClose,
  onUpdated,
}: {
  project: Project
  profile: DeploymentProfile
  onClose: () => void
  onUpdated: () => void
}) {
  const currentlyPublic = profile.targetType === 'gyulab_public'
  const [visibility, setVisibility] = useState<'private' | 'public'>(currentlyPublic ? 'public' : 'private')
  const [provider, setProvider] = useState<ExposureProvider>(profile.publicProvider ?? 'cloudflare-tunnel')
  const [accessMode, setAccessMode] = useState<ShareAccessMode>(
    profile.accessMode === 'invite_only' ? 'invite_only' : 'public',
  )
  const [expiresIn, setExpiresIn] = useState<ShareDuration>('always')

  const save = useMutation({
    mutationFn: () =>
      resourcesApi.updateProfileVisibility(
        project.name,
        profile.id,
        visibility === 'private'
          ? { visibility: 'private' }
          : { visibility: 'public', provider, accessMode, expiresIn },
      ),
    onSuccess: (res) => {
      onUpdated()
      toast.success(res.message)
      onClose()
    },
    onError: (err: Error) => toast.error(err.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Visibility &amp; Tunnel — {profile.name}</DialogTitle>
          <DialogDescription>
            Control whether <span className="font-mono text-foreground">{profile.runtimeProject?.name ?? project.name}</span> is restricted to Tailscale Private or exposed via Cloudflare Tunnel / Tailscale Funnel.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <Field label="Exposure">
            <Select className="w-full" value={visibility} onChange={(e) => setVisibility(e.target.value as 'private' | 'public')}>
              <option value="private">GyuLab Private (Tailscale only)</option>
              <option value="public">GyuLab Public (External Tunnel / Funnel)</option>
            </Select>
          </Field>

          {visibility === 'public' && (
            <div className="grid gap-3 sm:grid-cols-2 rounded-lg border border-border bg-surface p-3">
              <Field label="Provider">
                <Select className="w-full" value={provider} onChange={(e) => setProvider(e.target.value as ExposureProvider)}>
                  <option value="cloudflare-tunnel">Cloudflare Tunnel</option>
                  <option value="tailscale-funnel">Tailscale Funnel</option>
                </Select>
              </Field>
              <Field label="Access mode">
                <Select className="w-full" value={accessMode} onChange={(e) => setAccessMode(e.target.value as ShareAccessMode)}>
                  <option value="public">Open Public</option>
                  <option value="invite_only">Invite-Only</option>
                </Select>
              </Field>
              <div className="sm:col-span-2">
                <Field label="Duration">
                  <Select className="w-full" value={expiresIn} onChange={(e) => setExpiresIn(e.target.value as ShareDuration)}>
                    {DURATION_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </Select>
                </Field>
              </div>
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={save.isPending}>Cancel</Button>
          <Button onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Apply Visibility
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ProfileDialog({
  project,
  options,
  profile,
  externalServers,
  onClose,
  onSaved,
}: {
  project: Project
  options: ProfileOptions
  profile?: DeploymentProfile
  externalServers: { id: string; name: string; serverType: string; host: string }[]
  onClose: () => void
  onSaved: () => void
}) {
  const isManaged = Boolean(profile?.isDefault || profile?.runtimeProject)
  const [draft, setDraft] = useState<ProfileDraft>(() => (profile ? draftFromProfile(profile) : emptyDraft(project.name)))
  const [formError, setFormError] = useState<string | null>(null)
  const set = <K extends keyof ProfileDraft>(key: K, value: ProfileDraft[K]) => setDraft((d) => ({ ...d, [key]: value }))
  const external = isExternalTarget(draft.targetType)
  const locked = isManaged

  const { data: shareOverview } = useQuery({
    queryKey: ['public-share-overview'],
    queryFn: resourcesApi.getPublicShareOverview,
    enabled: !locked && draft.targetType === 'gyulab_public',
    retry: false,
  })
  const cfDomain = shareOverview?.cloudflareTunnel?.configuredDomain || ''
  const autoEnvName = suggestInternalEnvName(project.name, draft.environment)
  const autoInternalDomain = `${autoEnvName}.${siteConfig.internalDomain}`
  const autoPublicDomain = cfDomain ? `${autoEnvName}.${cfDomain}` : ''

  const save = useMutation({
    mutationFn: () => {
      const payload = toPayload(draft, isManaged)
      return profile
        ? resourcesApi.updateProjectProfile(project.name, profile.id, payload)
        : resourcesApi.createProjectProfile(project.name, payload)
    },
    onSuccess: (saved) => {
      onSaved()
      toast.success(`Profile "${saved.name}" ${profile ? 'updated' : 'created'}`)
      onClose()
    },
    onError: (err: Error) => setFormError(err.message),
  })

  const submit = () => {
    const problem = validateDraft(draft, isManaged)
    setFormError(problem)
    if (!problem) save.mutate()
  }

  const toggleEngine = (engine: ProfileDraft['database']['engines'][number]) => {
    const has = draft.database.engines.includes(engine)
    const engines =
      draft.database.mode === 'external' ? (has ? [] : [engine]) : has ? draft.database.engines.filter((e) => e !== engine) : [...draft.database.engines, engine]
    set('database', { ...draft.database, engines })
  }

  const targetCards: { id: ProfileDraft['targetType']; label: string; short: string; icon: React.ReactNode }[] = [
    { id: 'gyulab_private', label: 'GyuLab Private', short: 'Tailscale mesh', icon: <Lock className="h-3.5 w-3.5" /> },
    { id: 'gyulab_public', label: 'GyuLab Public', short: 'Tunnel / Funnel', icon: <Globe className="h-3.5 w-3.5" /> },
    { id: 'personal_cloud', label: 'Personal Cloud', short: 'SSH + Docker', icon: <Cloud className="h-3.5 w-3.5" /> },
    { id: 'school_server', label: 'School Server', short: 'SSH / SFTP', icon: <GraduationCap className="h-3.5 w-3.5" /> },
  ]
  const targetLocked = locked || (profile !== undefined && profile.status !== 'not_deployed')

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className={locked ? 'max-w-lg' : 'max-w-2xl'}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-primary" />
            {profile ? `Edit ${profile.name}` : 'New Deployment Profile'}
          </DialogTitle>
          <DialogDescription>
            {locked
              ? 'Update profile metadata and deployment approval settings. Infrastructure settings mirror the live environment.'
              : 'Configure an independent environment target. Store secrets in Variables after creating the profile.'}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {/* 1. Target Picker (new / editable profiles only) */}
          {!locked && (
            <div className="space-y-2">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Deployment Target</p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {targetCards.map((card) => {
                  const active = draft.targetType === card.id
                  return (
                    <button
                      key={card.id}
                      type="button"
                      disabled={targetLocked}
                      onClick={() => setDraft((d) => applyTarget(d, project.name, card.id))}
                      className={`rounded-lg border px-2.5 py-2 text-left transition-colors ${
                        active
                          ? 'border-primary bg-primary/10 text-foreground'
                          : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground'
                      } ${targetLocked ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer'}`}
                    >
                      <div className="flex items-center gap-1.5 text-xs font-semibold">
                        {card.icon}
                        <span className="truncate">{card.label}</span>
                      </div>
                      <p className="mt-0.5 text-[10px] opacity-75 truncate">{card.short}</p>
                    </button>
                  )
                })}
              </div>
              <p className="text-[11px] text-muted-foreground">{TARGET_HINTS[draft.targetType]}</p>
            </div>
          )}

          {/* 2. Basic Metadata */}
          <div className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Profile name">
                <Input value={draft.name} onChange={(e) => set('name', e.target.value)} placeholder="e.g. Local Dev, School Demo" maxLength={40} autoFocus />
              </Field>
              <Field label="Environment">
                <Select className="w-full" value={draft.environment} onChange={(e) => set('environment', e.target.value as ProfileDraft['environment'])}>
                  {options.environments.map((env) => (
                    <option key={env} value={env}>{ENVIRONMENT_LABELS[env]}</option>
                  ))}
                </Select>
              </Field>
            </div>
            <Field label="Description">
              <Input value={draft.description} onChange={(e) => set('description', e.target.value)} placeholder="Optional note about this environment" maxLength={280} />
            </Field>
            <label className="flex items-start gap-2.5 rounded-lg border border-border bg-surface px-3 py-2.5 text-xs text-foreground cursor-pointer">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={draft.requiresApproval}
                onChange={(e) => set('requiresApproval', e.target.checked)}
              />
              <span>
                <span className="font-medium">Require administrator deployment approval</span>
                <span className="block text-[11px] text-muted-foreground">
                  Enforces profile name confirmation and password re-authentication before redeploying.
                </span>
              </span>
            </label>
          </div>

          {/* 3a. Compact read-only summary for live/default profiles */}
          {locked && profile ? (
            <div className="rounded-lg border border-border bg-surface p-3.5 space-y-2 text-xs">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Live Environment (Read-Only)</p>
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div>
                  <span className="text-muted-foreground">Target: </span>
                  <span className="font-medium text-foreground">{TARGET_LABELS[profile.targetType]}</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Runtime: </span>
                  <span className="font-medium text-foreground">{RUNTIME_LABELS[profile.runtime]} · {ACCESS_LABELS[profile.accessMode]}</span>
                </div>
                <div className="col-span-2 truncate">
                  <span className="text-muted-foreground">Domain: </span>
                  <span className="font-mono text-foreground">{profile.domain || '—'}</span>
                </div>
                <div className="col-span-2 truncate">
                  <span className="text-muted-foreground">Database: </span>
                  <span className="text-foreground">{describeDatabase(profile.database)}</span>
                </div>
              </div>
            </div>
          ) : (
            <>
              {/* 3b. Target, Routing & Publish Folder */}
              <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Runtime &amp; Routing</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Runtime">
                    <Select className="w-full" value={draft.runtime} onChange={(e) => set('runtime', e.target.value as ProfileDraft['runtime'])}>
                      {options.runtimesByTarget[draft.targetType].map((runtime) => (
                        <option key={runtime} value={runtime}>{RUNTIME_LABELS[runtime]}</option>
                      ))}
                    </Select>
                  </Field>
                  <Field label="Access">
                    <Select className="w-full" value={draft.accessMode} onChange={(e) => set('accessMode', e.target.value as ProfileDraft['accessMode'])}>
                      {options.accessByTarget[draft.targetType].map((mode) => (
                        <option key={mode} value={mode}>{ACCESS_LABELS[mode]}</option>
                      ))}
                    </Select>
                  </Field>

                  {external && (
                    <>
                      <Field label="External server" hint="Register on the Servers page first.">
                        <Select className="w-full" value={draft.targetRef} onChange={(e) => set('targetRef', e.target.value)}>
                          <option value="">Select a registered server...</option>
                          {externalServers
                            .filter((s) => s.serverType === draft.targetType)
                            .map((s) => (
                              <option key={s.id} value={s.id}>{s.name} ({s.host})</option>
                            ))}
                        </Select>
                      </Field>
                      <Field label="Deploy directory" hint={draft.targetType === 'school_server' ? 'e.g. public_html/my-app' : 'e.g. /opt/gyulab/my-app'}>
                        <Input className="font-mono" value={draft.deployDir} onChange={(e) => set('deployDir', e.target.value)} />
                      </Field>
                      <div className="sm:col-span-2 space-y-1.5">
                        <Field label="Publish / Build folder" hint="Folder inside the project to upload (use dist or frontend/dist for React/Vue).">
                          <Input
                            className="font-mono"
                            placeholder="dist"
                            value={draft.appPath}
                            onChange={(e) => set('appPath', e.target.value)}
                          />
                        </Field>
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                          <span>Quick pick:</span>
                          {(['.', 'dist', 'build', 'frontend/dist', 'public'] as const).map((preset) => (
                            <button
                              key={preset}
                              type="button"
                              onClick={() => set('appPath', preset)}
                              className={`rounded border px-2 py-0.5 font-mono transition-colors cursor-pointer ${
                                (draft.appPath.trim() || '.') === preset
                                  ? 'border-primary bg-primary/10 text-primary'
                                  : 'border-border bg-background text-muted-foreground hover:text-foreground'
                              }`}
                            >
                              {preset === '.' ? '. (root)' : preset}
                            </button>
                          ))}
                        </div>
                      </div>
                    </>
                  )}

                  <div className="sm:col-span-2">
                    {external ? (
                      <Field label="Domain" hint="Optional external or school subdomain (e.g. app.example.edu)">
                        <Input
                          className="font-mono"
                          value={draft.domain}
                          onChange={(e) => set('domain', e.target.value)}
                          placeholder={draft.targetType === 'school_server' ? 'myproject.dcism.org' : 'app.example.com'}
                        />
                      </Field>
                    ) : (
                      <div className="rounded-lg border border-border bg-background px-3 py-2.5 space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] font-medium text-muted-foreground">Auto-Generated Domain</span>
                          <Badge variant="info" className="text-[10px]">
                            {ENVIRONMENT_PREFIX[draft.environment]}-*
                          </Badge>
                        </div>
                        {draft.targetType === 'gyulab_public' && autoPublicDomain && (
                          <p className="font-mono text-xs text-primary truncate">
                            https://{autoPublicDomain} <span className="text-[11px] text-muted-foreground">(Public · Cloudflare)</span>
                          </p>
                        )}
                        <p className="font-mono text-xs text-foreground truncate">
                          https://{autoInternalDomain}{' '}
                          <span className="text-[11px] text-muted-foreground">(Internal · Tailscale)</span>
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          Automatically assigned from the selected environment ({ENVIRONMENT_LABELS[draft.environment]}).
                        </p>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* 4. Source Override & Database */}
              <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Source &amp; Database</p>
                <div className="grid gap-3 sm:grid-cols-12">
                  <div className="sm:col-span-8">
                    <Field label="GitHub Repository (Optional)" hint="Leave empty to inherit the project's Git integration.">
                      <Input className="font-mono" value={draft.repoUrl} onChange={(e) => set('repoUrl', e.target.value)} placeholder="https://github.com/owner/repo" />
                    </Field>
                  </div>
                  <div className="sm:col-span-4">
                    <Field label="Branch">
                      <Input className="font-mono" disabled={!draft.repoUrl.trim()} value={draft.branch} onChange={(e) => set('branch', e.target.value)} placeholder="main" />
                    </Field>
                  </div>
                </div>

                <div className="border-t border-border pt-3 space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Field label="Database">
                      <Select
                        className="w-full"
                        value={draft.database.mode}
                        onChange={(e) => setDraft((d) => applyDatabaseMode(d, e.target.value as ProfileDraft['database']['mode']))}
                      >
                        {options.databaseModes
                          .filter((mode) => !(mode === 'isolated' && draft.targetType === 'school_server'))
                          .map((mode) => (
                            <option key={mode} value={mode}>
                              {mode === 'none' ? 'No database' : mode === 'isolated' ? 'Isolated (managed)' : 'External server'}
                            </option>
                          ))}
                      </Select>
                    </Field>
                    {draft.database.mode !== 'none' && (
                      <div className="space-y-1.5">
                        <p className="text-xs font-medium text-muted-foreground">Engines</p>
                        <div className="flex flex-wrap gap-3 pt-1.5">
                          {options.databaseEngines.map((engine) => (
                            <label key={engine} className="flex items-center gap-1.5 text-xs text-foreground cursor-pointer">
                              <input
                                type="checkbox"
                                checked={draft.database.engines.includes(engine)}
                                onChange={() => toggleEngine(engine)}
                              />
                              {engine}
                            </label>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  {draft.database.mode === 'external' && (
                    <div className="grid gap-3 sm:grid-cols-3">
                      <Field label="Host">
                        <Input className="font-mono" value={draft.database.host} onChange={(e) => set('database', { ...draft.database, host: e.target.value })} placeholder="db.example.com" />
                      </Field>
                      <Field label="Port" hint="Defaults per engine">
                        <Input
                          className="font-mono"
                          inputMode="numeric"
                          placeholder="5432"
                          value={draft.database.port ?? ''}
                          onChange={(e) => set('database', { ...draft.database, port: e.target.value ? Number(e.target.value) || null : null })}
                        />
                      </Field>
                      <Field label="Database name">
                        <Input className="font-mono" placeholder="app_db" value={draft.database.name} onChange={(e) => set('database', { ...draft.database, name: e.target.value })} />
                      </Field>
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </div>

        {formError && (
          <div role="alert" className="rounded-lg border border-status-danger/40 bg-status-danger/10 px-3 py-2 text-xs text-status-danger">
            {formError}
          </div>
        )}

        <DialogFooter className="border-t border-border pt-3.5">
          <Button variant="outline" onClick={onClose} disabled={save.isPending}>Cancel</Button>
          <Button onClick={submit} disabled={save.isPending}>
            {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {profile ? 'Save Changes' : 'Create Profile'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function EnvVarsDialog({
  project,
  profile,
  options,
  canManage,
  onClose,
  onChanged,
}: {
  project: Project
  profile: DeploymentProfile
  options: ProfileOptions
  canManage: boolean
  onClose: () => void
  onChanged: () => void
}) {
  const [key, setKey] = useState('')
  const [value, setValue] = useState('')
  const [secret, setSecret] = useState(true)

  const setVar = useMutation({
    mutationFn: () => resourcesApi.setProfileEnvVar(project.name, profile.id, key.trim().toUpperCase(), value, secret),
    onSuccess: () => {
      onChanged()
      toast.success(`${key.trim().toUpperCase()} saved`)
      setKey('')
      setValue('')
    },
    onError: (err: Error) => toast.error(err.message),
  })
  const removeVar = useMutation({
    mutationFn: (name: string) => resourcesApi.deleteProfileEnvVar(project.name, profile.id, name),
    onSuccess: () => onChanged(),
    onError: (err: Error) => toast.error(err.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Environment variables — {profile.name}</DialogTitle>
          <DialogDescription>
            Secret values are encrypted and write-only: they can be replaced but never viewed again. Names starting with GYULAB_ are reserved.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-2">
          {profile.envVars.length === 0 ? (
            <p className="text-xs text-muted-foreground">No variables defined.</p>
          ) : (
            profile.envVars.map((variable) => (
              <div key={variable.key} className="flex items-center justify-between gap-3 rounded-lg border border-border bg-surface px-3 py-2">
                <div className="min-w-0">
                  <p className="font-mono text-xs font-medium text-foreground">{variable.key}</p>
                  <p className="font-mono text-xs text-muted-foreground truncate">{variable.secret ? '••••••••  (secret)' : variable.value}</p>
                </div>
                {canManage && (
                  <Button variant="ghost" size="icon-sm" aria-label={`Remove ${variable.key}`} disabled={removeVar.isPending} onClick={() => removeVar.mutate(variable.key)}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                )}
              </div>
            ))
          )}
          <p className="text-[11px] text-muted-foreground">{profile.envVars.length}/{options.maxEnvVars} variables</p>
        </div>

        {canManage && (
          <form
            className="space-y-3 border-t border-border pt-4"
            onSubmit={(e) => {
              e.preventDefault()
              if (key.trim()) setVar.mutate()
            }}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Name">
                <Input className="font-mono" value={key} onChange={(e) => setKey(e.target.value)} placeholder="API_URL" maxLength={64} />
              </Field>
              <Field label="Value">
                <Input className="font-mono" type={secret ? 'password' : 'text'} autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} />
              </Field>
            </div>
            <div className="flex items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-foreground cursor-pointer">
                <input type="checkbox" checked={secret} onChange={(e) => setSecret(e.target.checked)} />
                Secret (hide value after saving)
              </label>
              <Button type="submit" size="sm" disabled={!key.trim() || setVar.isPending}>
                {setVar.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Save Variable
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}

function ExternalDeployDialog({
  project,
  profile,
  onClose,
  onDeployed,
}: {
  project: Project
  profile: DeploymentProfile
  onClose: () => void
  onDeployed: () => void
}) {
  const [confirmName, setConfirmName] = useState('')
  const [password, setPassword] = useState('')
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const deploy = useMutation({
    mutationFn: () =>
      resourcesApi.deployExternalProfile(project.name, profile.id, {
        ...(profile.requiresApproval ? { confirmName: confirmName.trim(), password } : {}),
      }),
    onSuccess: (res) => {
      onDeployed()
      toast.success(res.message)
      onClose()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })
  const canSubmit = (!profile.requiresApproval || (confirmName.trim() === profile.name && password.length > 0)) && !deploy.isPending

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Deploy to External Server — {profile.name}</DialogTitle>
          <DialogDescription>
            Packages project files (excluding .env), verifies SHA-256 transfer integrity, and deploys to the assigned server.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {profile.requiresApproval && (
            <>
              <Field label={`Type "${profile.name}" to approve`}>
                <Input className="font-mono" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} placeholder={profile.name} />
              </Field>
              <Field label="Administrator password">
                <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
              </Field>
            </>
          )}
          {errorMsg && <p role="alert" className="text-xs text-status-danger">{errorMsg}</p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={deploy.isPending}>Cancel</Button>
          <Button onClick={() => { setErrorMsg(null); deploy.mutate() }} disabled={!canSubmit}>
            {deploy.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Deploy Now
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ExternalLogsDialog({ project, profile, onClose }: { project: Project; profile: DeploymentProfile; onClose: () => void }) {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['external-status', project.name, profile.id],
    queryFn: () => resourcesApi.getExternalStatus(project.name, profile.id, 120),
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Remote Status &amp; Logs — {profile.name}</DialogTitle>
          <DialogDescription>{data ? `${data.serverName} · ${data.status}` : 'Querying remote server...'}</DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <Skeleton className="h-48 w-full" />
        ) : error ? (
          <p className="text-xs text-status-danger">{(error as Error).message}</p>
        ) : (
          <div className="rounded-lg border border-border bg-[#070709] p-3 font-mono text-xs text-zinc-300 max-h-80 overflow-y-auto space-y-1">
            {(data?.logs ?? []).length === 0 ? (
              <div className="text-zinc-500">No remote logs returned.</div>
            ) : (
              data?.logs.map((ln, idx) => <div key={idx} className="whitespace-pre-wrap break-all">{ln}</div>)
            )}
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => void refetch()}>Refresh</Button>
          <Button size="sm" onClick={onClose}>Close</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ExternalReleasesDialog({
  project,
  profile,
  onClose,
  onRolledBack,
}: {
  project: Project
  profile: DeploymentProfile
  onClose: () => void
  onRolledBack: () => void
}) {
  const { data: releases = [], isLoading } = useQuery({
    queryKey: ['external-releases', project.name, profile.id],
    queryFn: () => resourcesApi.listExternalReleases(project.name, profile.id),
  })
  const [selectedId, setSelectedId] = useState('')
  const [confirmName, setConfirmName] = useState('')
  const [password, setPassword] = useState('')
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const rollback = useMutation({
    mutationFn: () => resourcesApi.rollbackExternalProfile(project.name, profile.id, { releaseId: selectedId, confirmName: confirmName.trim(), password }),
    onSuccess: (res) => {
      onRolledBack()
      toast.success(res.message)
      onClose()
    },
    onError: (e: Error) => setErrorMsg(e.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>External Releases &amp; Rollback — {profile.name}</DialogTitle>
          <DialogDescription>Select a previous verified release to restore on the remote server.</DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <Skeleton className="h-32 w-full" />
        ) : releases.length === 0 ? (
          <p className="text-xs text-muted-foreground">No external releases recorded yet.</p>
        ) : (
          <div className="space-y-3">
            <div className="max-h-48 overflow-y-auto space-y-1.5">
              {releases.map((rel) => (
                <label key={rel.id} className="flex items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs cursor-pointer">
                  <span className="flex items-center gap-2 min-w-0">
                    <input type="radio" name="ext-release" checked={selectedId === rel.id} onChange={() => setSelectedId(rel.id)} />
                    <span className="font-mono font-semibold">{rel.version}</span>
                    <span className="font-mono text-muted-foreground truncate">sha256:{rel.archiveSha256.slice(0, 12)}</span>
                  </span>
                  <span className="text-muted-foreground shrink-0">{formatRelativeTime(rel.createdAt)}</span>
                </label>
              ))}
            </div>
            {selectedId && (
              <div className="grid gap-3 sm:grid-cols-2 border-t border-border pt-3">
                <Field label={`Type "${profile.name}" to confirm`}>
                  <Input className="font-mono" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} placeholder={profile.name} />
                </Field>
                <Field label="Administrator password">
                  <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
                </Field>
              </div>
            )}
            {errorMsg && <p role="alert" className="text-xs text-status-danger">{errorMsg}</p>}
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={rollback.isPending}>Cancel</Button>
          <Button
            disabled={!selectedId || confirmName.trim() !== profile.name || !password || rollback.isPending}
            onClick={() => { setErrorMsg(null); rollback.mutate() }}
          >
            {rollback.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Approve &amp; Rollback
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
