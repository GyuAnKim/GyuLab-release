import {
  AlertTriangle,
  Archive,
  ArrowUpRight,
  Box,
  Clock,
  Cpu,
  Database,
  FolderGit2,
  HardDrive,
  MemoryStick,
  Network,
  Plus,
  Rocket,
  ShieldCheck,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { PermissionGuard } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/feedback'
import { PageHeader } from '@/components/ui/page-header'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { useOverviewQuery } from '@/features/overview/use-overview'
import { cn, formatBytes, formatDuration, formatRelativeTime } from '@/lib/utils'
import type { TimeRange } from '@/types/domain'

function formatUptime(seconds: number): string {
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  return `${days}d ${hours}h`
}

const timeRanges: TimeRange[] = ['1h', '6h', '24h', '7d']

export function OverviewPage() {
  const { data, isLoading, isError, error, refetch } = useOverviewQuery()
  const [range, setRange] = useState<TimeRange>('24h')

  if (isLoading) {
    return (
      <div className="space-y-5">
        <Skeleton className="h-10 w-64" />
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <Skeleton className="h-80 lg:col-span-2" />
          <Skeleton className="h-80" />
        </div>
      </div>
    )
  }

  if (isError || !data) {
    return (
      <Card className="p-8 text-center space-y-3">
        <p className="text-base font-medium text-foreground">Failed to load overview telemetry</p>
        <p className="text-sm text-muted-foreground">{error?.message ?? 'Unexpected management API error'}</p>
        <Button size="sm" onClick={() => void refetch()}>
          Retry
        </Button>
      </Card>
    )
  }

  const { server } = data
  if (!server) return <div className="space-y-5"><PageHeader title="My Projects" description="Assigned project activity"/><div className="grid grid-cols-2 gap-4"><Card className="p-5"><p className="text-muted-foreground text-sm">Assigned projects</p><strong className="text-2xl">{data.totalProjects}</strong></Card><Card className="p-5"><p className="text-muted-foreground text-sm">Running projects</p><strong className="text-2xl">{data.runningProjects}</strong></Card></div><Button asChild><Link to="/projects">View projects</Link></Button></div>
  const memoryPercent = Math.round((server.memoryUsedGb / server.memoryTotalGb) * 100)
  const diskPercent = Math.round((server.diskUsedGb / server.diskTotalGb) * 100)
  const chartData = data.metrics[range]

  return (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        badge={
          <Badge variant="healthy" className="font-mono">
            Phase 9 · {server.phase9ChecksPassed}/{server.phase9ChecksTotal}
          </Badge>
        }
        description={
          <span className="font-mono text-xs sm:text-sm">
            {server.hostname} · {server.os} · Tailscale {server.tailscaleIp}
          </span>
        }
        actions={
          <>
            <Button variant="outline" asChild>
              <Link to="/projects">
                <FolderGit2 className="h-4 w-4" />
                Projects
              </Link>
            </Button>
            <PermissionGuard permission="projects:create">
              <Button asChild>
                <Link to="/projects?create=1">
                  <Plus className="h-4 w-4" />
                  New Project
                </Link>
              </Button>
            </PermissionGuard>
          </>
        }
      />

      {/* Primary KPI Row */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
            <span>Projects</span>
            <FolderGit2 className="h-4 w-4" />
          </div>
          <div className="mt-2.5 flex items-baseline gap-2.5">
            <span className="text-3xl font-semibold tracking-tight tabular-nums">{data.totalProjects}</span>
            <span className="text-xs font-medium text-status-healthy tabular-nums">{data.runningProjects} running</span>
          </div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
            <span>Active Databases</span>
            <Database className="h-4 w-4" />
          </div>
          <div className="mt-2.5 flex items-baseline gap-2.5">
            <span className="text-3xl font-semibold tracking-tight tabular-nums">{data.activeDatabases}</span>
            {data.detachedDatabases > 0 && (
              <span className="text-xs font-medium text-status-warning tabular-nums">{data.detachedDatabases} detached</span>
            )}
          </div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
            <span>Containers</span>
            <Box className="h-4 w-4" />
          </div>
          <div className="mt-2.5 flex items-baseline gap-2.5">
            <span className="text-3xl font-semibold tracking-tight tabular-nums">{server.runningContainers}</span>
            <span className="text-xs text-muted-foreground tabular-nums">of {server.totalContainers} total</span>
          </div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
            <span>Server Uptime</span>
            <Clock className="h-4 w-4" />
          </div>
          <div className="mt-2.5 flex items-baseline gap-2.5">
            <span className="text-3xl font-semibold tracking-tight tabular-nums font-mono">
              {formatUptime(server.uptimeSeconds)}
            </span>
            <span className="text-xs text-muted-foreground font-mono">
              load {server.loadAverage[0].toFixed(2)}
            </span>
          </div>
        </Card>
      </div>

      {/* Resource Gauges + Charts */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card className="xl:col-span-2 flex flex-col">
          <CardHeader className="flex-wrap">
            <div>
              <CardTitle>CPU &amp; Memory Utilization</CardTitle>
              <p className="text-xs text-muted-foreground mt-0.5">Host telemetry for {server.hostname}</p>
            </div>
            <div className="flex items-center gap-1 rounded-lg border border-border bg-surface p-1">
              {timeRanges.map((tr) => (
                <button
                  key={tr}
                  type="button"
                  onClick={() => setRange(tr)}
                  className={cn(
                    'rounded-md px-2.5 py-1 font-mono text-xs transition-colors cursor-pointer',
                    range === tr
                      ? 'bg-card text-foreground shadow-2xs border border-border'
                      : 'text-muted-foreground hover:text-foreground border border-transparent',
                  )}
                >
                  {tr}
                </button>
              ))}
            </div>
          </CardHeader>
          <CardContent className="flex-1 min-h-[250px]">
            <div className="mb-4 flex flex-wrap items-center gap-5 text-xs">
              <div className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-primary" />
                <span className="text-muted-foreground">CPU</span>
                <span className="font-mono font-semibold tabular-nums text-foreground">{server.cpuPercent}%</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-status-healthy" />
                <span className="text-muted-foreground">Memory</span>
                <span className="font-mono font-semibold tabular-nums text-foreground">{memoryPercent}%</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-muted-foreground">Disk</span>
                <span className="font-mono font-semibold tabular-nums text-foreground">{diskPercent}%</span>
              </div>
            </div>

            <div className="h-[210px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartData} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                  <defs>
                    <linearGradient id="cpuGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.28} />
                      <stop offset="95%" stopColor="#3b82f6" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="memGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#22c55e" stopOpacity={0.2} />
                      <stop offset="95%" stopColor="#22c55e" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                  <XAxis
                    dataKey="time"
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    domain={[0, 100]}
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                    axisLine={false}
                    tickLine={false}
                    tickFormatter={(v) => `${v}%`}
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'var(--popover)',
                      border: '1px solid var(--border-strong)',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="cpu"
                    name="CPU %"
                    stroke="#3b82f6"
                    strokeWidth={1.75}
                    fill="url(#cpuGrad)"
                  />
                  <Area
                    type="monotone"
                    dataKey="memory"
                    name="Memory %"
                    stroke="#22c55e"
                    strokeWidth={1.5}
                    fill="url(#memGrad)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>

        {/* System Resources & Network Traffic */}
        <Card className="flex flex-col">
          <CardHeader>
            <CardTitle>Node Resources</CardTitle>
            <Badge variant="outline" className="font-mono">
              Docker {server.dockerVersion}
            </Badge>
          </CardHeader>
          <CardContent className="space-y-4 flex-1">
            <ResourceBar
              icon={<Cpu className="h-4 w-4" />}
              label="CPU"
              value={`${server.cpuPercent}%`}
              sublabel={`${server.cpuCores} threads`}
              percent={server.cpuPercent}
            />
            <ResourceBar
              icon={<MemoryStick className="h-4 w-4" />}
              label="Memory"
              value={`${server.memoryUsedGb} / ${server.memoryTotalGb} GB`}
              sublabel={`${memoryPercent}% used`}
              percent={memoryPercent}
              colorClass="bg-status-healthy"
            />
            <ResourceBar
              icon={<HardDrive className="h-4 w-4" />}
              label="Disk"
              value={`${server.diskUsedGb} / ${server.diskTotalGb} GB`}
              sublabel={`${diskPercent}% used`}
              percent={diskPercent}
              colorClass="bg-status-info"
            />

            <div className="pt-3 border-t border-border">
              <div className="flex items-center justify-between text-xs mb-2">
                <span className="flex items-center gap-1.5 text-muted-foreground">
                  <Network className="h-4 w-4" />
                  Network Traffic (Mbps)
                </span>
                <span className="font-mono text-xs text-muted-foreground">{range}</span>
              </div>
              <div className="h-[72px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={chartData} margin={{ top: 2, right: 0, left: 0, bottom: 0 }}>
                    <Area
                      type="monotone"
                      dataKey="netInMbps"
                      name="RX Mbps"
                      stroke="#3b82f6"
                      strokeWidth={1.25}
                      fill="#3b82f6"
                      fillOpacity={0.12}
                    />
                    <Area
                      type="monotone"
                      dataKey="netOutMbps"
                      name="TX Mbps"
                      stroke="#a1a1aa"
                      strokeWidth={1.25}
                      fill="#a1a1aa"
                      fillOpacity={0.08}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Infrastructure Health + Alerts */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card className="xl:col-span-2 overflow-hidden">
          <CardHeader>
            <CardTitle>Infrastructure Services Health</CardTitle>
            <Link
              to="/security"
              className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors"
            >
              CRL expires in {server.crlExpiresInDays}d
              <ArrowUpRight className="h-3.5 w-3.5" />
            </Link>
          </CardHeader>
          <div className="divide-y divide-border">
            {data.infraServices.map((svc) => (
              <div key={svc.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-foreground">{svc.name}</span>
                    <span className="font-mono text-xs text-muted-foreground">{svc.version}</span>
                  </div>
                  <p className="text-xs text-muted-foreground truncate">{svc.detail}</p>
                </div>
                <div className="flex items-center gap-4 shrink-0">
                  <span className="hidden sm:inline font-mono text-xs text-muted-foreground">{svc.uptime}</span>
                  <StatusIndicator status={svc.status} />
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>System Alerts</CardTitle>
            <Badge variant="warning" className="font-mono">
              {data.alerts.filter((a) => !a.acknowledged).length} open
            </Badge>
          </CardHeader>
          <CardContent className="space-y-3">
            {data.alerts.map((alert) => (
              <div
                key={alert.id}
                className={cn(
                  'rounded-lg border p-3 space-y-1.5',
                  alert.severity === 'warning'
                    ? 'border-status-warning/30 bg-status-warning/6'
                    : 'border-border bg-surface',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                    {alert.severity === 'warning' ? (
                      <AlertTriangle className="h-4 w-4 text-status-warning shrink-0" />
                    ) : (
                      <ShieldCheck className="h-4 w-4 text-status-info shrink-0" />
                    )}
                    <span>{alert.title}</span>
                  </div>
                  <span className="font-mono text-xs text-muted-foreground shrink-0">
                    {formatRelativeTime(alert.timestamp)}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground leading-relaxed">{alert.message}</p>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      {/* Recent Deployments / Backups / Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Rocket className="h-4 w-4 text-muted-foreground" />
              Recent Deployments
            </CardTitle>
          </CardHeader>
          <div className="divide-y divide-border">
            {data.recentDeployments.slice(0, 4).map((dep) => (
              <Link
                key={dep.id}
                to={`/projects/${dep.projectName}?tab=deployments`}
                className="flex items-center justify-between gap-3 px-5 py-3 text-sm hover:bg-accent/50 transition-colors"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-medium text-foreground">{dep.projectName}</span>
                    <span className="font-mono text-xs text-muted-foreground">{dep.version}</span>
                  </div>
                  <p className="text-xs text-muted-foreground truncate">
                    {formatDuration(dep.durationSeconds)} · {formatRelativeTime(dep.startedAt)}
                  </p>
                </div>
                <StatusIndicator status={dep.status} />
              </Link>
            ))}
          </div>
        </Card>

        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Archive className="h-4 w-4 text-muted-foreground" />
              Recent Backups
            </CardTitle>
          </CardHeader>
          <div className="divide-y divide-border">
            {data.recentBackups.slice(0, 4).map((bkp) => (
              <div key={bkp.id} className="flex items-center justify-between gap-3 px-5 py-3 text-sm">
                <div className="min-w-0">
                  <p className="font-mono font-medium text-foreground truncate">{bkp.targetName}</p>
                  <p className="text-xs text-muted-foreground">
                    {formatBytes(bkp.sizeBytes)} · {formatRelativeTime(bkp.createdAt)}
                  </p>
                </div>
                <Badge variant={bkp.verified ? 'healthy' : 'warning'}>
                  {bkp.verified ? 'Verified' : 'Pending'}
                </Badge>
              </div>
            ))}
          </div>
        </Card>

        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle>Recent Activity</CardTitle>
          </CardHeader>
          <div className="divide-y divide-border">
            {data.recentActivity.slice(0, 4).map((act) => (
              <div key={act.id} className="px-5 py-3 text-sm space-y-0.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-medium text-foreground truncate">{act.action}</span>
                  <span className="font-mono text-xs text-muted-foreground shrink-0">
                    {formatRelativeTime(act.timestamp)}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground truncate">
                  {act.targetName} — {act.details}
                </p>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  )
}

function ResourceBar({
  icon,
  label,
  value,
  sublabel,
  percent,
  colorClass = 'bg-primary',
}: {
  icon: React.ReactNode
  label: string
  value: string
  sublabel: string
  percent: number
  colorClass?: string
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="flex items-center gap-1.5 text-muted-foreground">
          {icon}
          {label}
        </span>
        <span className="font-mono font-medium text-foreground tabular-nums">{value}</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-secondary">
        <div
          className={cn('h-full rounded-full transition-[width] duration-300', colorClass)}
          style={{ width: `${Math.min(100, Math.max(2, percent))}%` }}
        />
      </div>
      <p className="text-xs text-muted-foreground tabular-nums">{sublabel}</p>
    </div>
  )
}
