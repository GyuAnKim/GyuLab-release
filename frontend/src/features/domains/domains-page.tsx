import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Cloud,
  ExternalLink,
  Globe,
  Loader2,
  Lock,
  RefreshCw,
  Settings2,
  ShieldCheck,
  UserCheck,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/feedback'
import { Input, SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { useProjectsQuery } from '@/features/projects/use-projects'
import { formatRelativeTime, formatTimestamp } from '@/lib/utils'
import { siteConfig } from '@/lib/site-config'

export function DomainsPage() {
  const qc = useQueryClient()
  const canManage = usePermission('projects:manage')
  const { data: projects = [], isLoading } = useProjectsQuery()
  const { data: shareOverview, isLoading: overviewLoading } = useQuery({
    queryKey: ['public-share-overview'],
    queryFn: () => resourcesApi.getPublicShareOverview(),
    enabled: canManage,
  })

  const [query, setQuery] = useState('')
  const [cfDialogOpen, setCfDialogOpen] = useState(false)
  const [cfDomainInput, setCfDomainInput] = useState('')
  const [cfPassword, setCfPassword] = useState('')

  const certMutation = useMutation({
    mutationFn: () => resourcesApi.provisionTailscaleCert(),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['public-share-overview'] })
      toast.success(`Verified public HTTPS certificate for ${res.domain}`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const cfSaveMutation = useMutation({
    mutationFn: () => resourcesApi.updateCloudflareDomain(cfDomainInput.trim(), cfPassword),
    onSuccess: (res) => {
      setCfDialogOpen(false)
      setCfPassword('')
      void qc.invalidateQueries({ queryKey: ['public-share-overview'] })
      void qc.invalidateQueries({ queryKey: ['public-share-providers'] })
      toast.success(
        res.configuredDomain
          ? `Cloudflare domain "${res.configuredDomain}" saved`
          : 'Cloudflare domain configuration cleared',
      )
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return projects
    return projects.filter(
      (p) =>
        p.domain.toLowerCase().includes(q) ||
        p.name.toLowerCase().includes(q) ||
        (p.publicExposure?.publicUrl ?? '').toLowerCase().includes(q),
    )
  }, [projects, query])

  const pagination = usePagination(filtered, 6)
  const ts = shareOverview?.tailscaleFunnel
  const cf = shareOverview?.cloudflareTunnel
  const activeShares = shareOverview?.activeShares ?? []

  return (
    <div className="space-y-5">
      <PageHeader
        title="Domains & HTTPS Certificates"
        description={
          <>
            External public routing (Tailscale Funnel &amp; Cloudflare Tunnel), TLS certificate lifecycle, invite-gated shares, and internal{' '}
            <span className="font-mono text-foreground">*.{siteConfig.internalDomain}</span> PKI.
          </>
        }
        badge={
          <Badge variant="healthy" className="font-mono">
            <ShieldCheck className="h-3.5 w-3.5" />
            TLSv1.3 Enforced
          </Badge>
        }
      />

      {/* External Public Access & TLS Certificates */}
      {canManage && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Tailscale Funnel & Public Let's Encrypt TLS */}
          <Card>
            <CardHeader className="flex-wrap">
              <div className="flex items-center gap-2">
                <Globe className="h-4 w-4 text-status-info" />
                <CardTitle>Tailscale Funnel &amp; Public TLS</CardTitle>
              </div>
              {overviewLoading ? (
                <Badge variant="outline">Checking…</Badge>
              ) : ts?.available ? (
                <Badge variant="healthy">Funnel Ready</Badge>
              ) : (
                <Badge variant="warning">Policy Disabled</Badge>
              )}
            </CardHeader>
            <CardContent className="space-y-3.5 text-xs">
              {overviewLoading || !ts ? (
                <Skeleton className="h-28 w-full" />
              ) : (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    <div className="rounded-lg border border-border bg-surface p-3 space-y-1">
                      <span className="text-muted-foreground">Public Funnel Domain</span>
                      <p className="font-mono font-medium text-foreground truncate">
                        {ts.domain || 'Not connected'}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border bg-surface p-3 space-y-1">
                      <span className="text-muted-foreground">Public HTTPS Certificate</span>
                      <p className="font-mono font-medium text-foreground">
                        {ts.certificate?.expiresAt
                          ? `${ts.certificate.daysRemaining ?? 0}d remaining`
                          : ts.httpsEnabled
                            ? 'Auto-managed (Let’s Encrypt)'
                            : 'Unavailable'}
                      </p>
                    </div>
                  </div>

                  {ts.certificate && (
                    <div className="rounded-lg border border-border bg-surface px-3 py-2 font-mono text-[11px] text-muted-foreground space-y-0.5">
                      <p className="truncate">Issuer: {ts.certificate.issuer}</p>
                      {ts.certificate.expiresAt && (
                        <p>Expires: {formatTimestamp(ts.certificate.expiresAt)}</p>
                      )}
                    </div>
                  )}

                  {/* Funnel 3-Port Allocation */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-muted-foreground font-medium">Funnel HTTPS Port Pool</span>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={!ts.available || certMutation.isPending}
                        onClick={() => certMutation.mutate()}
                      >
                        <RefreshCw className={certMutation.isPending ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'} />
                        Verify / Issue TLS Cert
                      </Button>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      {ts.ports.map((p) => (
                        <div
                          key={p.publicPort}
                          className="rounded-md border border-border bg-surface px-3 py-2 space-y-1"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono font-semibold text-foreground">:{p.publicPort}</span>
                            {p.projectName ? (
                              <Badge variant={p.accessMode === 'invite_only' ? 'info' : 'warning'}>
                                {p.accessMode === 'invite_only' ? 'Invite' : 'Public'}
                              </Badge>
                            ) : (
                              <Badge variant="outline">Free</Badge>
                            )}
                          </div>
                          <p className="font-mono text-[11px] text-muted-foreground truncate">
                            {p.projectName ? p.projectName : `Gateway :${p.gatewayPort}`}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </CardContent>
          </Card>

          {/* Cloudflare Tunnel & Owned Domain Management */}
          <Card>
            <CardHeader className="flex-wrap">
              <div className="flex items-center gap-2">
                <Cloud className="h-4 w-4 text-status-warning" />
                <CardTitle>Cloudflare Tunnel &amp; Custom Domain</CardTitle>
              </div>
              {overviewLoading ? (
                <Badge variant="outline">Checking…</Badge>
              ) : cf?.available ? (
                <Badge variant="healthy">Tunnel Active</Badge>
              ) : cf?.configuredDomain ? (
                <Badge variant="warning">Daemon Offline</Badge>
              ) : (
                <Badge variant="outline">No Domain Yet</Badge>
              )}
            </CardHeader>
            <CardContent className="space-y-3.5 text-xs">
              {overviewLoading || !cf ? (
                <Skeleton className="h-28 w-full" />
              ) : (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    <div className="rounded-lg border border-border bg-surface p-3 space-y-1">
                      <span className="text-muted-foreground">Configured Domain</span>
                      <p className="font-mono font-medium text-foreground truncate">
                        {cf.configuredDomain ? cf.wildcardPattern : 'Not configured yet'}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border bg-surface p-3 space-y-1">
                      <span className="text-muted-foreground">Origin Loopback Gateway</span>
                      <p className="font-mono font-medium text-foreground">{cf.gatewayEndpoint}</p>
                    </div>
                  </div>

                  <div className="rounded-lg border border-border bg-surface px-3 py-2.5 space-y-1 text-muted-foreground">
                    <p>
                      <span className="font-mono text-foreground">cloudflared</span> binary:{' '}
                      <strong>{cf.binaryInstalled ? 'Installed' : 'Not installed'}</strong> · service:{' '}
                      <strong>{cf.serviceActive ? 'Active' : 'Inactive'}</strong>
                    </p>
                    {cf.reason && <p className="text-[11px]">{cf.reason}</p>}
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-0.5">
                    <span className="text-[11px] text-muted-foreground">
                      Ready to connect whenever you register an external domain.
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setCfDomainInput(cf.configuredDomain || '')
                        setCfPassword('')
                        setCfDialogOpen(true)
                      }}
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                      Configure Domain
                    </Button>
                  </div>
                </>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* Active Shared Projects Summary */}
      {canManage && activeShares.length > 0 && (
        <Card>
          <CardHeader className="flex-wrap">
            <CardTitle>Active External Project Shares</CardTitle>
            <Badge variant="info" className="font-mono">
              {activeShares.length} active
            </Badge>
          </CardHeader>
          <CardContent className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            {activeShares.map((s) => (
              <div
                key={s.projectId}
                className="rounded-lg border border-border bg-surface p-3.5 flex items-start justify-between gap-3"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-foreground">{s.projectName}</span>
                    {s.accessMode === 'invite_only' ? (
                      <Badge variant="info">
                        <UserCheck className="h-3 w-3" />
                        Invite-Only
                      </Badge>
                    ) : (
                      <Badge variant="warning">Open Public</Badge>
                    )}
                    <Badge variant="outline" className="font-mono">
                      {s.provider === 'tailscale-funnel' ? 'Funnel' : 'Cloudflare'}
                    </Badge>
                  </div>
                  <a
                    href={s.publicUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-mono text-primary hover:underline truncate max-w-full"
                  >
                    <span className="truncate">{s.publicUrl}</span>
                    <ExternalLink className="h-3 w-3 shrink-0" />
                  </a>
                  <p className="font-mono text-[11px] text-muted-foreground">
                    Invites: {s.activeInvites ?? 0} · Sessions: {s.activeSessions ?? 0}
                    {s.expiresAt ? ` · Expires ${formatRelativeTime(s.expiresAt)}` : ' · Always on'}
                  </p>
                </div>
                <Button size="sm" variant="outline" asChild>
                  <Link to={`/projects/${s.projectName}?tab=domains`}>Manage</Link>
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Search + Internal Domain Registry */}
      <div className="flex items-center gap-2.5">
        <SearchInput
          value={query}
          onChange={(v) => {
            setQuery(v)
            pagination.setPage(1)
          }}
          placeholder="Search internal or external domains, projects..."
        />
      </div>

      <div className="space-y-3">
        <Card className="overflow-hidden">
          <CardHeader className="flex-wrap">
            <CardTitle className="flex items-center gap-2">
              <Lock className="h-4 w-4 text-muted-foreground" />
              Internal Domain Registry (*.{siteConfig.internalDomain})
            </CardTitle>
            <span className="font-mono text-xs text-muted-foreground">
              CRL: http://{siteConfig.internalDomain}/.well-known/gyulab-root.crl
            </span>
          </CardHeader>
          {isLoading ? (
            <CardContent>
              <Skeleton className="h-48 w-full" />
            </CardContent>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Internal Domain</th>
                    <th className="px-4 py-3">Project</th>
                    <th className="px-4 py-3">External Access</th>
                    <th className="px-4 py-3">HTTPS / TLS</th>
                    <th className="px-4 py-3">Root CA Expires</th>
                    <th className="px-4 py-3">DNS</th>
                    <th className="px-4 py-3 text-right">Manage</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pagination.pageItems.map((p) => (
                    <tr key={p.id} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 whitespace-nowrap">
                        <a
                          href={`https://${p.domain}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 font-mono font-medium text-foreground hover:text-primary transition-colors"
                        >
                          <span>{p.domain}</span>
                          <ExternalLink className="h-3.5 w-3.5 opacity-70" />
                        </a>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <Link
                          to={`/projects/${p.name}`}
                          className="font-mono text-muted-foreground hover:text-foreground"
                        >
                          {p.name}
                        </Link>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        {p.visibility !== 'public' ? (
                          <Badge variant="outline">Private</Badge>
                        ) : p.publicExposure?.accessMode === 'invite_only' ? (
                          <Badge variant="info">Invite-Only</Badge>
                        ) : (
                          <Badge variant="warning">Public</Badge>
                        )}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <Badge variant={p.httpsEnabled ? 'healthy' : 'warning'}>
                          {p.httpsEnabled ? 'TLSv1.3 · Valid' : 'HTTP'}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {formatTimestamp(p.certExpiresAt).split(' ')[0]}
                      </td>
                      <td className="px-4 py-3">
                        <StatusIndicator status="healthy" />
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap">
                        <Button size="sm" variant="ghost" asChild>
                          <Link to={`/projects/${p.name}?tab=domains`}>Share &amp; TLS</Link>
                        </Button>
                      </td>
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
          pageSizeOptions={[6, 12, 24]}
          onPageChange={pagination.setPage}
          onPageSizeChange={pagination.setPageSize}
        />
      </div>

      {/* Cloudflare Tunnel Domain Setup Dialog */}
      <Dialog open={cfDialogOpen} onOpenChange={setCfDialogOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Configure Cloudflare Tunnel Domain</DialogTitle>
            <DialogDescription>
              When you purchase a domain later, register a wildcard route (<code className="font-mono">*.yourdomain.com → http://127.0.0.1:18787</code>) in your Cloudflare Tunnel and save the base domain here. Leave blank to clear.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-xs">
            <div className="space-y-1.5">
              <label className="block font-medium text-foreground">Owned Base Domain</label>
              <Input
                value={cfDomainInput}
                onChange={(e) => setCfDomainInput(e.target.value)}
                placeholder="yourdomain.org (leave empty to clear)"
                className="font-mono"
              />
            </div>
            <div className="space-y-1.5">
              <label className="block font-medium text-foreground">Administrator Password (Step-up Auth)</label>
              <Input
                type="password"
                value={cfPassword}
                onChange={(e) => setCfPassword(e.target.value)}
                placeholder="Enter your password"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCfDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              disabled={!cfPassword || cfSaveMutation.isPending}
              onClick={() => cfSaveMutation.mutate()}
            >
              {cfSaveMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Save Domain Setting
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
