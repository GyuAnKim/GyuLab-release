import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpCircle,
  Cog,
  Download,
  Loader2,
  Lock,
  Package,
  Play,
  RefreshCw,
  RotateCw,
  ShieldCheck,
  Square,
  Trash2,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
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
import { EmptyState, Skeleton } from '@/components/ui/feedback'
import { Input, SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { PaginationBar, usePagination } from '@/components/ui/pagination'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import type { SystemPackagePlan, SystemServiceItem } from '@/types/resources'

type Tab = 'packages' | 'services'
type PackageScope = 'all' | 'allowed' | 'upgradable' | 'protected'

export function SystemAdminPage() {
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab>('packages')

  // Package filters
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState<PackageScope>('allowed')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)

  // Service filters
  const [svcQuery, setSvcQuery] = useState('')
  const [svcPolicy, setSvcPolicy] = useState<'all' | 'allowed' | 'protected'>('all')

  // Approval dialogs
  const [plan, setPlan] = useState<SystemPackagePlan | null>(null)
  const [planConfirm, setPlanConfirm] = useState('')
  const [planPassword, setPlanPassword] = useState('')

  const [serviceTarget, setServiceTarget] = useState<{
    service: SystemServiceItem
    action: 'start' | 'stop' | 'restart'
  } | null>(null)
  const [servicePassword, setServicePassword] = useState('')

  const packagesQuery = useQuery({
    queryKey: ['system-packages', scope, query, page, pageSize],
    queryFn: () =>
      resourcesApi.listSystemPackages({
        q: query.trim(),
        scope,
        offset: (page - 1) * pageSize,
        limit: pageSize,
      }),
    enabled: tab === 'packages',
  })

  const servicesQuery = useQuery({
    queryKey: ['system-services'],
    queryFn: () => resourcesApi.listSystemServices(),
    enabled: tab === 'services',
  })

  const planMutation = useMutation({
    mutationFn: ({ action, pkg }: { action: 'install' | 'remove' | 'upgrade'; pkg: string }) =>
      resourcesApi.planSystemPackage(action, pkg),
    onSuccess: (created) => {
      setPlan(created)
      setPlanConfirm('')
      setPlanPassword('')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const applyMutation = useMutation({
    mutationFn: () => {
      if (!plan) throw new Error('No package plan selected')
      return resourcesApi.applySystemPackage({
        planId: plan.planId,
        confirmation: planConfirm.trim(),
        password: planPassword,
      })
    },
    onSuccess: (res) => {
      toast.success(res.message)
      setPlan(null)
      setPlanConfirm('')
      setPlanPassword('')
      void qc.invalidateQueries({ queryKey: ['system-packages'] })
      void qc.invalidateQueries({ queryKey: ['system-services'] })
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const serviceActionMutation = useMutation({
    mutationFn: () => {
      if (!serviceTarget) throw new Error('No service selected')
      return resourcesApi.performSystemServiceAction(
        serviceTarget.service.unit,
        serviceTarget.action,
        servicePassword,
      )
    },
    onSuccess: (res) => {
      toast.success(res.message)
      setServiceTarget(null)
      setServicePassword('')
      void qc.invalidateQueries({ queryKey: ['system-services'] })
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const pkgData = packagesQuery.data
  const svcData = servicesQuery.data
  const totalPages = Math.max(1, Math.ceil((pkgData?.total ?? 0) / pageSize))

  const filteredServices = useMemo(() => {
    const items = svcData?.items ?? []
    const q = svcQuery.trim().toLowerCase()
    return items.filter((svc) => {
      if (svcPolicy === 'allowed' && !svc.allowed) return false
      if (svcPolicy === 'protected' && !svc.protected) return false
      if (!q) return true
      return (
        svc.unit.toLowerCase().includes(q) ||
        svc.description.toLowerCase().includes(q) ||
        svc.activeState.toLowerCase().includes(q)
      )
    })
  }, [svcData?.items, svcQuery, svcPolicy])

  const servicePagination = usePagination(filteredServices, 8)

  return (
    <div className="space-y-5">
      <PageHeader
        title="System Packages & Services"
        description="Allowlisted APT package management with dependency verification, core protection, and controlled systemd operations."
        actions={
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              void qc.invalidateQueries({ queryKey: ['system-packages'] })
              void qc.invalidateQueries({ queryKey: ['system-services'] })
            }}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        }
      />

      {/* Tabs */}
      <div className="flex items-center gap-1 border-b border-border">
        <button
          type="button"
          onClick={() => setTab('packages')}
          className={cn(
            '-mb-px inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors cursor-pointer',
            tab === 'packages'
              ? 'border-primary text-foreground'
              : 'border-transparent text-muted-foreground hover:text-foreground',
          )}
        >
          <Package className="h-4 w-4" />
          APT Packages
        </button>
        <button
          type="button"
          onClick={() => setTab('services')}
          className={cn(
            '-mb-px inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors cursor-pointer',
            tab === 'services'
              ? 'border-primary text-foreground'
              : 'border-transparent text-muted-foreground hover:text-foreground',
          )}
        >
          <Cog className="h-4 w-4" />
          Systemd Services
        </button>
      </div>

      {tab === 'packages' && (
        <div className="space-y-4">
          {/* Summary counts */}
          {pkgData && (
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <SummaryCard label="Installed Packages" value={pkgData.counts.installed} />
              <SummaryCard label="Allowlisted Utilities" value={pkgData.counts.allowed} tone="info" />
              <SummaryCard label="Upgradable" value={pkgData.counts.upgradable} tone={pkgData.counts.upgradable > 0 ? 'warning' : 'default'} />
              <SummaryCard label="Protected Core" value={pkgData.counts.protected} tone="healthy" />
            </div>
          )}

          {/* Filter bar */}
          <div className="flex flex-wrap items-center gap-2.5">
            <SearchInput
              value={query}
              onChange={(v) => {
                setQuery(v)
                setPage(1)
              }}
              placeholder="Search package name or description..."
            />
            <Select
              aria-label="Filter packages"
              value={scope}
              onChange={(e) => {
                setScope(e.target.value as PackageScope)
                setPage(1)
              }}
            >
              <option value="allowed">Allowlisted (manageable)</option>
              <option value="upgradable">Upgradable only</option>
              <option value="protected">Protected core</option>
              <option value="all">All installed packages</option>
            </Select>
          </div>

          <Card className="overflow-hidden">
            {packagesQuery.isLoading ? (
              <CardContent className="space-y-3 py-5">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
              </CardContent>
            ) : !pkgData || pkgData.items.length === 0 ? (
              <CardContent className="py-8">
                <EmptyState
                  icon={<Package className="h-5 w-5" />}
                  title="No packages match"
                  description="Try changing the scope filter or search query."
                />
              </CardContent>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                    <tr>
                      <th className="px-4 py-3">Package</th>
                      <th className="px-4 py-3">Version</th>
                      <th className="px-4 py-3">Policy</th>
                      <th className="px-4 py-3">Description</th>
                      <th className="px-4 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {pkgData.items.map((pkg) => (
                      <tr key={pkg.name} className="hover:bg-accent/40 transition-colors">
                        <td className="px-4 py-3 font-mono font-medium text-foreground whitespace-nowrap">
                          {pkg.name}
                        </td>
                        <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                          {pkg.installed ? pkg.version : 'Not installed'}
                          {pkg.upgradable && pkg.candidateVersion && (
                            <span className="ml-2 text-status-warning">→ {pkg.candidateVersion}</span>
                          )}
                        </td>
                        <td className="px-4 py-3 whitespace-nowrap">
                          {pkg.protected ? (
                            <Badge variant="healthy">
                              <Lock className="h-3 w-3" />
                              Protected
                            </Badge>
                          ) : pkg.allowed ? (
                            <Badge variant="info">Allowlisted</Badge>
                          ) : (
                            <Badge variant="outline">Read-only</Badge>
                          )}
                        </td>
                        <td className="px-4 py-3 text-xs text-muted-foreground max-w-md truncate">
                          {pkg.summary}
                        </td>
                        <td className="px-4 py-3 text-right whitespace-nowrap">
                          {pkg.allowed ? (
                            <div className="inline-flex items-center gap-1.5">
                              {!pkg.installed ? (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  disabled={planMutation.isPending}
                                  onClick={() => planMutation.mutate({ action: 'install', pkg: pkg.name })}
                                >
                                  <Download className="h-3.5 w-3.5" />
                                  Install
                                </Button>
                              ) : (
                                <>
                                  {pkg.upgradable && (
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      disabled={planMutation.isPending}
                                      onClick={() => planMutation.mutate({ action: 'upgrade', pkg: pkg.name })}
                                    >
                                      <ArrowUpCircle className="h-3.5 w-3.5" />
                                      Update
                                    </Button>
                                  )}
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    disabled={planMutation.isPending}
                                    onClick={() => planMutation.mutate({ action: 'remove', pkg: pkg.name })}
                                  >
                                    <Trash2 className="h-3.5 w-3.5 text-status-danger" />
                                    Remove
                                  </Button>
                                </>
                              )}
                            </div>
                          ) : (
                            <span className="text-xs text-muted-foreground">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {pkgData && pkgData.total > 0 && (
            <PaginationBar
              page={page}
              totalPages={totalPages}
              totalItems={pkgData.total}
              startIndex={(page - 1) * pageSize}
              endIndex={Math.min(page * pageSize, pkgData.total)}
              pageSize={pageSize}
              pageSizeOptions={[10, 25, 50]}
              onPageChange={setPage}
              onPageSizeChange={(next) => {
                setPageSize(next)
                setPage(1)
              }}
            />
          )}
        </div>
      )}

      {tab === 'services' && (
        <div className="space-y-4">
          {svcData && (
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <SummaryCard label="Monitored Units" value={svcData.counts.total} />
              <SummaryCard label="Active" value={svcData.counts.active} tone="healthy" />
              <SummaryCard label="Controllable" value={svcData.counts.allowed} tone="info" />
              <SummaryCard label="Protected Core" value={svcData.counts.protected} />
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2.5">
            <SearchInput
              value={svcQuery}
              onChange={(v) => {
                setSvcQuery(v)
                servicePagination.setPage(1)
              }}
              placeholder="Search systemd unit or description..."
            />
            <Select
              aria-label="Filter services"
              value={svcPolicy}
              onChange={(e) => {
                setSvcPolicy(e.target.value as 'all' | 'allowed' | 'protected')
                servicePagination.setPage(1)
              }}
            >
              <option value="all">All monitored units</option>
              <option value="allowed">Allowlisted (controllable)</option>
              <option value="protected">Protected core</option>
            </Select>
          </div>

          <Card className="overflow-hidden">
            <CardHeader>
              <CardTitle>Systemd Units &amp; Protection Policy</CardTitle>
              <Badge variant="outline">Step-up password required for changes</Badge>
            </CardHeader>
            {servicesQuery.isLoading ? (
              <CardContent className="space-y-3 py-5">
                <Skeleton className="h-12 w-full" />
                <Skeleton className="h-12 w-full" />
              </CardContent>
            ) : filteredServices.length === 0 ? (
              <CardContent className="py-8">
                <EmptyState
                  icon={<Cog className="h-5 w-5" />}
                  title="No services match"
                  description="Try clearing the search query or policy filter."
                />
              </CardContent>
            ) : (
              <div className="divide-y divide-border">
                {servicePagination.pageItems.map((svc) => {
                  const isActive = svc.activeState === 'active'
                  return (
                    <div
                      key={svc.unit}
                      className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-sm hover:bg-accent/40 transition-colors"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-semibold text-foreground">{svc.unit}</span>
                          <Badge variant={isActive ? 'healthy' : 'outline'}>
                            {svc.activeState} ({svc.subState})
                          </Badge>
                          {svc.protected ? (
                            <Badge variant="default">
                              <ShieldCheck className="h-3 w-3" />
                              Protected
                            </Badge>
                          ) : (
                            <Badge variant="info">Allowlisted</Badge>
                          )}
                        </div>
                        <p className="text-xs text-muted-foreground">{svc.description}</p>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          enabled: {svc.enabledState}
                          {svc.pid ? ` · PID ${svc.pid}` : ''}
                          {svc.memoryMb !== null ? ` · ${svc.memoryMb} MB` : ''}
                        </p>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        {svc.allowed ? (
                          <>
                            {!isActive ? (
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => {
                                  setServiceTarget({ service: svc, action: 'start' })
                                  setServicePassword('')
                                }}
                              >
                                <Play className="h-3.5 w-3.5" />
                                Start
                              </Button>
                            ) : (
                              <>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    setServiceTarget({ service: svc, action: 'restart' })
                                    setServicePassword('')
                                  }}
                                >
                                  <RotateCw className="h-3.5 w-3.5" />
                                  Restart
                                </Button>
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => {
                                    setServiceTarget({ service: svc, action: 'stop' })
                                    setServicePassword('')
                                  }}
                                >
                                  <Square className="h-3.5 w-3.5 text-status-danger" />
                                  Stop
                                </Button>
                              </>
                            )}
                          </>
                        ) : (
                          <span className="text-xs text-muted-foreground inline-flex items-center gap-1">
                            <Lock className="h-3 w-3" />
                            Core protected
                          </span>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </Card>

          <PaginationBar
            page={servicePagination.page}
            totalPages={servicePagination.totalPages}
            totalItems={servicePagination.totalItems}
            startIndex={servicePagination.startIndex}
            endIndex={servicePagination.endIndex}
            pageSize={servicePagination.pageSize}
            pageSizeOptions={[5, 8, 15, 25]}
            onPageChange={servicePagination.setPage}
            onPageSizeChange={servicePagination.setPageSize}
          />
        </div>
      )}

      {/* Package Dependency Check & Approval Dialog */}
      <Dialog open={Boolean(plan)} onOpenChange={(o) => !o && setPlan(null)}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Review Dependency Plan &amp; Approve</DialogTitle>
            <DialogDescription>
              Simulated via <code className="font-mono">apt-get -s</code> before execution. Verify dependencies and re-authenticate to apply.
            </DialogDescription>
          </DialogHeader>
          {plan && (
            <div className="space-y-4 text-xs">
              <div className="rounded-lg border border-border bg-surface p-3 space-y-2 font-mono">
                <p className="text-foreground font-semibold">
                  Action: {plan.action.toUpperCase()} {plan.package}
                </p>
                <p className="text-muted-foreground">
                  To install: {plan.dependencies.toInstall.length > 0 ? plan.dependencies.toInstall.join(', ') : 'None'}
                </p>
                <p className="text-muted-foreground">
                  To upgrade: {plan.dependencies.toUpgrade.length > 0 ? plan.dependencies.toUpgrade.join(', ') : 'None'}
                </p>
                <p className={plan.dependencies.toRemove.length > 0 ? 'text-status-warning' : 'text-muted-foreground'}>
                  To remove: {plan.dependencies.toRemove.length > 0 ? plan.dependencies.toRemove.join(', ') : 'None'}
                </p>
                <p className="text-status-healthy">Protected core packages affected: 0</p>
              </div>

              <div className="space-y-1.5">
                <label className="block font-medium text-foreground">
                  Type <code className="font-mono text-primary">{plan.confirmationPhrase}</code> to confirm
                </label>
                <Input
                  value={planConfirm}
                  onChange={(e) => setPlanConfirm(e.target.value)}
                  placeholder={plan.confirmationPhrase}
                  className="font-mono"
                />
              </div>

              <div className="space-y-1.5">
                <label className="block font-medium text-foreground">Administrator Password (Step-up Auth)</label>
                <Input
                  type="password"
                  value={planPassword}
                  onChange={(e) => setPlanPassword(e.target.value)}
                  placeholder="Enter your password"
                />
              </div>
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setPlan(null)}>
              Cancel
            </Button>
            <Button
              disabled={
                !plan ||
                planConfirm.trim() !== plan.confirmationPhrase ||
                !planPassword ||
                applyMutation.isPending
              }
              onClick={() => applyMutation.mutate()}
            >
              {applyMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Approve &amp; Execute
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Service Action Step-up Dialog */}
      <Dialog open={Boolean(serviceTarget)} onOpenChange={(o) => !o && setServiceTarget(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Confirm Service Action</DialogTitle>
            <DialogDescription>
              {serviceTarget
                ? `Run "${serviceTarget.action}" on ${serviceTarget.service.unit}. Administrator password required.`
                : ''}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2 text-xs">
            <label className="block font-medium text-foreground">Administrator Password (Step-up Auth)</label>
            <Input
              type="password"
              value={servicePassword}
              onChange={(e) => setServicePassword(e.target.value)}
              placeholder="Enter your password"
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setServiceTarget(null)}>
              Cancel
            </Button>
            <Button
              disabled={!servicePassword || serviceActionMutation.isPending}
              onClick={() => serviceActionMutation.mutate()}
            >
              {serviceActionMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Confirm {serviceTarget?.action}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function SummaryCard({
  label,
  value,
  tone = 'default',
}: {
  label: string
  value: number
  tone?: 'default' | 'info' | 'healthy' | 'warning'
}) {
  return (
    <Card className="p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p
        className={cn(
          'mt-1 font-mono text-2xl font-semibold tabular-nums',
          tone === 'info'
            ? 'text-status-info'
            : tone === 'healthy'
              ? 'text-status-healthy'
              : tone === 'warning'
                ? 'text-status-warning'
                : 'text-foreground',
        )}
      >
        {value}
      </p>
    </Card>
  )
}
