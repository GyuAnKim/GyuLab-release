import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Ban,
  ChevronDown,
  Clock,
  Copy,
  Globe,
  KeyRound,
  Link2,
  Loader2,
  Lock,
  Plus,
  ShieldCheck,
  Trash2,
  UserCheck,
  X,
} from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { request } from '@/api/http'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { useUpdateVisibilityMutation } from '@/features/projects/use-projects'
import { cn, formatRelativeTime, formatTimestamp } from '@/lib/utils'
import type {
  ExposureProvider,
  Project,
  PublicShareProviders,
  ShareAccessMode,
  ShareDuration,
} from '@/types/domain'

type ShareChoice = 'private' | 'invite_only' | 'public'

const durationLabels: Record<ShareDuration, string> = {
  '1h': '1 hour',
  '24h': '24 hours',
  '7d': '7 days',
  '30d': '30 days',
  always: 'Always on',
}

function initialChoice(project: Project): ShareChoice {
  if (project.visibility !== 'public') return 'private'
  return project.publicExposure?.accessMode === 'invite_only' ? 'invite_only' : 'public'
}

export function ProjectVisibilityCard({ project }: { project: Project }) {
  const qc = useQueryClient()
  const canManage = usePermission('projects:manage')
  const updateMutation = useUpdateVisibilityMutation(project.id)

  const [choiceDraft, setChoiceDraft] = useState<ShareChoice | null>(null)
  const [providerDraft, setProviderDraft] = useState<ExposureProvider | null>(null)
  const [expiresInDraft, setExpiresInDraft] = useState<ShareDuration | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [showTlsDetails, setShowTlsDetails] = useState(false)

  // Invite creation state
  const [inviteLabel, setInviteLabel] = useState('')
  const [inviteExpires, setInviteExpires] = useState<ShareDuration>('24h')
  const [inviteMaxUses, setInviteMaxUses] = useState('')
  const [invitePin, setInvitePin] = useState('')
  const [revealedInviteUrl, setRevealedInviteUrl] = useState<string | null>(null)
  const [revokeAllOpen, setRevokeAllOpen] = useState(false)

  const { data: providers, isError: providerError } = useQuery({
    queryKey: ['public-share-providers'],
    queryFn: () => request<PublicShareProviders>('/public-share/providers'),
    enabled: canManage,
  })

  const { data: inviteData } = useQuery({
    queryKey: ['project-invites', project.name],
    queryFn: () => resourcesApi.listProjectInvites(project.name),
    enabled: canManage && project.visibility === 'public',
  })

  const choice = choiceDraft ?? initialChoice(project)
  const defaultProvider: ExposureProvider =
    project.publicExposure?.provider ??
    (providers?.['cloudflare-tunnel']?.available ? 'cloudflare-tunnel' : 'tailscale-funnel')
  const provider = providerDraft ?? defaultProvider
  const expiresIn = expiresInDraft ?? (project.publicExposure?.expiresIn ?? '24h')

  const publicUrl = project.publicExposure?.provider === provider ? project.publicExposure.publicUrl : ''
  const providerReady = providers?.[provider]?.available ?? false
  const isExternal = choice !== 'private'
  const liveAccessMode: ShareAccessMode | null =
    project.visibility === 'public' ? (project.publicExposure?.accessMode ?? 'public') : null

  const invalidateShareState = () => {
    void qc.invalidateQueries({ queryKey: ['project-invites', project.name] })
    void qc.invalidateQueries({ queryKey: ['project-showcase', project.name] })
    void qc.invalidateQueries({ queryKey: ['public-share-overview'] })
    void qc.invalidateQueries({ queryKey: ['projects'] })
    void qc.invalidateQueries({ queryKey: ['projects', project.name] })
  }

  const commitSave = async () => {
    const targetVisibility = choice === 'private' ? 'private' : 'public'
    const accessMode: ShareAccessMode | undefined =
      choice === 'invite_only' ? 'invite_only' : choice === 'public' ? 'public' : undefined
    await updateMutation.mutateAsync({
      visibility: targetVisibility,
      provider: targetVisibility === 'public' ? provider : undefined,
      accessMode,
      expiresIn: targetVisibility === 'public' ? expiresIn : undefined,
    })
    setChoiceDraft(null)
    setConfirmOpen(false)
    invalidateShareState()
  }

  const handleSave = () => {
    if (isExternal) {
      setConfirmOpen(true)
      return
    }
    void commitSave()
  }

  const createInviteMutation = useMutation({
    mutationFn: () => {
      const parsedUses = inviteMaxUses.trim() ? Number.parseInt(inviteMaxUses.trim(), 10) : null
      return resourcesApi.createProjectInvite(project.name, {
        label: inviteLabel.trim(),
        expiresIn: inviteExpires,
        maxUses: parsedUses && parsedUses > 0 ? parsedUses : null,
        pin: invitePin.trim() || undefined,
      })
    },
    onSuccess: (res) => {
      setRevealedInviteUrl(res.inviteUrl)
      setInviteLabel('')
      setInviteMaxUses('')
      setInvitePin('')
      invalidateShareState()
      toast.success('Invite link generated.')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const revokeInviteMutation = useMutation({
    mutationFn: (inviteId: string) => resourcesApi.revokeProjectInvite(project.name, inviteId),
    onSuccess: (res) => {
      setRevealedInviteUrl(null)
      invalidateShareState()
      toast.success(`Invite revoked (${res.revokedSessions} active session(s) terminated)`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const revokeAllMutation = useMutation({
    mutationFn: () => resourcesApi.revokeAllProjectInvites(project.name),
    onSuccess: (res) => {
      setRevokeAllOpen(false)
      setRevealedInviteUrl(null)
      invalidateShareState()
      toast.success(`Revoked ${res.revokedInvites} invite(s) and ${res.revokedSessions} session(s)`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deleteInviteMutation = useMutation({
    mutationFn: (inviteId: string) => resourcesApi.deleteProjectInvite(project.name, inviteId),
    onSuccess: (res) => {
      setRevealedInviteUrl(null)
      invalidateShareState()
      toast.success(`Deleted invite "${res.label}"`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const clearInactiveMutation = useMutation({
    mutationFn: () => resourcesApi.clearInactiveProjectInvites(project.name),
    onSuccess: (res) => {
      setRevealedInviteUrl(null)
      invalidateShareState()
      toast.success(`Cleared ${res.deletedInvites} inactive invite(s)`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const copyUrl = (label: string, url: string) => {
    void navigator.clipboard?.writeText(url)
    toast.success(`${label} copied`)
  }

  const invites = inviteData?.invites ?? []

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex-wrap">
          <div className="flex items-center gap-2">
            <Globe className="h-4 w-4 text-primary" />
            <CardTitle>Domain &amp; Access</CardTitle>
            {project.visibility !== 'public' ? (
              <Badge variant="outline">Private</Badge>
            ) : liveAccessMode === 'invite_only' ? (
              <Badge variant="info">Invite-Only</Badge>
            ) : (
              <Badge variant="warning">Public</Badge>
            )}
          </div>
          <Badge variant="healthy">HTTPS Active</Badge>
        </CardHeader>

        <CardContent className="space-y-4 text-xs">
          {/* Unified Internal Domain bar + collapsible TLS details */}
          <div className="rounded-lg border border-border bg-surface px-3.5 py-2.5 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="text-[10px] uppercase tracking-wider text-muted-foreground">Internal Domain (Tailscale)</p>
                <p className="font-mono text-xs text-foreground truncate">https://{project.domain}</p>
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2 text-xs text-muted-foreground"
                  onClick={() => setShowTlsDetails((v) => !v)}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  TLS
                  <ChevronDown className={cn('h-3 w-3 transition-transform', showTlsDetails && 'rotate-180')} />
                </Button>
                <Button
                  type="button"
                  size="icon-sm"
                  variant="outline"
                  aria-label="Copy internal URL"
                  onClick={() => copyUrl('Internal URL', `https://${project.domain}`)}
                >
                  <Copy className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>

            {showTlsDetails && (
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 border-t border-border pt-2 text-[11px]">
                <div>
                  <span className="text-muted-foreground">Issuer: </span>
                  <span className="text-foreground">GyuLab Private CA</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Proxy: </span>
                  <span className="text-foreground">Nginx TLSv1.3</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Expires: </span>
                  <span className="font-mono text-foreground">{formatTimestamp(project.certExpiresAt)}</span>
                </div>
              </div>
            )}
          </div>

          {/* Compact 3-Column Access Mode Selector */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
            {(
              [
                {
                  id: 'private' as const,
                  title: 'Private',
                  desc: 'Tailscale mesh only',
                  icon: <Lock className="h-3.5 w-3.5 text-muted-foreground" />,
                  activeClass: 'border-primary bg-primary/[0.06]',
                },
                {
                  id: 'invite_only' as const,
                  title: 'Invite-Only',
                  desc: 'Gated by invite link & PIN',
                  icon: <UserCheck className="h-3.5 w-3.5 text-status-info" />,
                  activeClass: 'border-status-info/70 bg-status-info/[0.06]',
                  recommended: true,
                },
                {
                  id: 'public' as const,
                  title: 'Public',
                  desc: 'Open URL until expiry',
                  icon: <Globe className="h-3.5 w-3.5 text-status-warning" />,
                  activeClass: 'border-status-warning/70 bg-status-warning/[0.06]',
                },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                disabled={!canManage}
                onClick={() => setChoiceDraft(opt.id)}
                className={cn(
                  'rounded-lg border p-3 text-left transition-colors space-y-1',
                  choice === opt.id ? opt.activeClass : 'border-border bg-surface hover:border-border-strong',
                  canManage ? 'cursor-pointer' : 'opacity-80 cursor-default',
                )}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span className="flex items-center gap-1.5 font-medium text-foreground">
                    {opt.icon}
                    {opt.title}
                  </span>
                  {'recommended' in opt && opt.recommended && (
                    <Badge variant="info" className="text-[10px]">Recommended</Badge>
                  )}
                </div>
                <p className="text-[11px] text-muted-foreground">{opt.desc}</p>
              </button>
            ))}
          </div>

          {/* External provider & share window (only when external) */}
          {isExternal && (
            <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label htmlFor="exposure-provider" className="text-[11px] font-medium text-muted-foreground">
                    External HTTPS Provider
                  </label>
                  <Select
                    id="exposure-provider"
                    disabled={!canManage}
                    value={provider}
                    onChange={(e) => setProviderDraft(e.target.value as ExposureProvider)}
                    className="w-full"
                  >
                    <option value="cloudflare-tunnel">Cloudflare Tunnel (Custom Domain)</option>
                    <option value="tailscale-funnel">Tailscale Funnel (*.ts.net)</option>
                  </Select>
                </div>

                <div className="space-y-1">
                  <label htmlFor="exposure-duration" className="text-[11px] font-medium text-muted-foreground flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    Share Window
                  </label>
                  <Select
                    id="exposure-duration"
                    disabled={!canManage}
                    value={expiresIn}
                    onChange={(e) => setExpiresInDraft(e.target.value as ShareDuration)}
                    className="w-full"
                  >
                    {(Object.keys(durationLabels) as ShareDuration[]).map((key) => (
                      <option key={key} value={key}>
                        {durationLabels[key]}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>

              {canManage && !providerReady && (
                <p className="text-xs text-status-warning" role="status">
                  {providerError
                    ? 'Unable to read provider configuration.'
                    : providers?.[provider]?.reason ?? 'Checking provider configuration…'}
                </p>
              )}

              {publicUrl && (
                <div className="flex items-center gap-1.5">
                  <Input id="public-share-url" readOnly value={publicUrl} className="font-mono text-xs" />
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="outline"
                    aria-label="Copy public URL"
                    onClick={() => copyUrl('External URL', publicUrl)}
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </Button>
                </div>
              )}
            </div>
          )}

          {canManage && (
            <div className="flex justify-end">
              <Button
                size="sm"
                variant={isExternal ? 'outline' : 'default'}
                disabled={updateMutation.isPending || (isExternal && !providerReady)}
                onClick={handleSave}
              >
                {updateMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Save Access Mode
              </Button>
            </div>
          )}
        </CardContent>

        <ConfirmActionDialog
          open={confirmOpen}
          onOpenChange={setConfirmOpen}
          title={choice === 'invite_only' ? 'Enable Invite-Only External Share?' : 'Expose Project Publicly?'}
          targetResource={project.name}
          impactDescription={
            choice === 'invite_only'
              ? `Opens ${provider === 'tailscale-funnel' ? 'Tailscale Funnel' : 'Cloudflare Tunnel'} (${durationLabels[expiresIn]}) gated by GyuLab Invite Links.`
              : `Enables open internet access via ${provider === 'tailscale-funnel' ? 'Tailscale Funnel' : 'Cloudflare Tunnel'} (${durationLabels[expiresIn]}).`
          }
          variant="warning"
          confirmLabel={choice === 'invite_only' ? 'Enable Invite-Only Share' : 'Enable Public Share'}
          isPending={updateMutation.isPending}
          onConfirm={commitSave}
        />
      </Card>

      {/* Invite Links Manager (only when Invite-Only is live) */}
      {canManage && liveAccessMode === 'invite_only' && choice === 'invite_only' && (
        <Card>
          <CardHeader className="flex-wrap">
            <div className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-status-info" />
              <CardTitle>Invite Links</CardTitle>
              <Badge variant="outline" className="font-mono">
                {invites.filter((i) => i.status === 'active').length} active
              </Badge>
            </div>
            <div className="flex items-center gap-1.5">
              {invites.some((i) => i.status !== 'active') && (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7 px-2.5 text-xs"
                  disabled={clearInactiveMutation.isPending}
                  onClick={() => clearInactiveMutation.mutate()}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Clear Inactive
                </Button>
              )}
              {invites.some((i) => i.status === 'active' || i.activeSessions > 0) && (
                <Button size="sm" variant="ghost" className="h-7 px-2.5 text-xs text-status-danger" onClick={() => setRevokeAllOpen(true)}>
                  <Ban className="h-3.5 w-3.5" />
                  Revoke All
                </Button>
              )}
            </div>
          </CardHeader>

          <CardContent className="space-y-3 text-xs">
            <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5 items-end rounded-lg border border-border bg-surface p-3">
              <div className="sm:col-span-4 space-y-1">
                <label className="block text-[11px] font-medium text-muted-foreground">Recipient / Note</label>
                <Input value={inviteLabel} onChange={(e) => setInviteLabel(e.target.value)} placeholder="e.g. Prof. Kim" />
              </div>
              <div className="sm:col-span-3 space-y-1">
                <label className="block text-[11px] font-medium text-muted-foreground">Expires</label>
                <Select value={inviteExpires} onChange={(e) => setInviteExpires(e.target.value as ShareDuration)} className="w-full">
                  {(Object.keys(durationLabels) as ShareDuration[]).map((k) => (
                    <option key={k} value={k}>{durationLabels[k]}</option>
                  ))}
                </Select>
              </div>
              <div className="sm:col-span-2 space-y-1">
                <label className="block text-[11px] font-medium text-muted-foreground">Max Uses</label>
                <Input type="number" min={1} max={1000} value={inviteMaxUses} onChange={(e) => setInviteMaxUses(e.target.value)} placeholder="∞" className="font-mono" />
              </div>
              <div className="sm:col-span-3 space-y-1">
                <label className="block text-[11px] font-medium text-muted-foreground">PIN (Optional)</label>
                <Input type="password" value={invitePin} onChange={(e) => setInvitePin(e.target.value)} placeholder="4–16 chars" className="font-mono" />
              </div>
              <div className="sm:col-span-12 flex justify-end">
                <Button size="sm" disabled={!inviteLabel.trim() || createInviteMutation.isPending} onClick={() => createInviteMutation.mutate()}>
                  {createInviteMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                  Generate Link
                </Button>
              </div>
            </div>

            {revealedInviteUrl && (
              <div className="rounded-lg border border-status-info/40 bg-status-info/10 p-3 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-status-info">Invite Link Ready (shown once)</span>
                  <div className="flex items-center gap-1">
                    <Button size="sm" variant="outline" onClick={() => copyUrl('Invite Link', revealedInviteUrl)}>
                      <Copy className="h-3.5 w-3.5" />
                      Copy
                    </Button>
                    <Button size="icon-sm" variant="ghost" aria-label="Dismiss invite link" onClick={() => setRevealedInviteUrl(null)}>
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="rounded border border-border bg-[#070709] px-2.5 py-1.5 font-mono text-[11px] text-zinc-200 break-all">
                  {revealedInviteUrl}
                </div>
              </div>
            )}

            {invites.length > 0 && (
              <div className="rounded-lg border border-border divide-y divide-border overflow-hidden">
                {invites.map((inv) => (
                  <div key={inv.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 hover:bg-accent/40 transition-colors">
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-foreground">{inv.label}</span>
                        <Badge variant={inv.status === 'active' ? 'healthy' : inv.status === 'revoked' ? 'danger' : 'outline'} className="text-[10px]">
                          {inv.status}
                        </Badge>
                        {inv.pinProtected && (
                          <Badge variant="info" className="text-[10px]">
                            <KeyRound className="h-3 w-3" /> PIN
                          </Badge>
                        )}
                      </div>
                      <p className="font-mono text-[11px] text-muted-foreground">
                        Uses {inv.useCount}/{inv.maxUses ?? '∞'} · {inv.activeSessions} session(s)
                        {inv.status === 'active' && inv.expiresAt ? ` · expires ${formatRelativeTime(inv.expiresAt)}` : ''}
                      </p>
                    </div>
                    <div className="flex items-center gap-1">
                      {inv.status === 'active' && (
                        <Button size="sm" variant="ghost" className="h-7 px-2 text-status-warning" disabled={revokeInviteMutation.isPending} onClick={() => revokeInviteMutation.mutate(inv.id)}>
                          Revoke
                        </Button>
                      )}
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-status-danger"
                        aria-label={`Delete invite ${inv.label}`}
                        disabled={deleteInviteMutation.isPending}
                        onClick={() => deleteInviteMutation.mutate(inv.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <ConfirmActionDialog
        open={revokeAllOpen}
        onOpenChange={setRevokeAllOpen}
        title="Revoke All Invite Links?"
        targetResource={project.name}
        impactDescription="Invalidates every active invite link and terminates all active visitor sessions."
        variant="destructive"
        confirmPhrase={project.name}
        confirmLabel="Revoke All Access"
        isPending={revokeAllMutation.isPending}
        onConfirm={async () => {
          await revokeAllMutation.mutateAsync()
        }}
      />
    </div>
  )
}
