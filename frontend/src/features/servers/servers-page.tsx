import { useQuery } from '@tanstack/react-query'
import { Cpu, HardDrive, MemoryStick, Network, Server, ShieldCheck, Thermometer, Zap } from 'lucide-react'
import { resourcesApi } from '@/api/resources-client'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/feedback'
import { PageHeader } from '@/components/ui/page-header'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { ExternalServersSection } from '@/features/servers/external-servers-section'

function formatUptime(seconds: number): string {
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  return `${d}d ${h}h`
}

export function ServersPage() {
  const { data: servers = [], isLoading } = useQuery({
    queryKey: ['servers'],
    queryFn: resourcesApi.listServers,
  })

  return (
    <div className="space-y-5">
      <PageHeader
        title="Servers"
        description="Managed host inventory structured to support future multi-node expansion."
        badge={
          <Badge variant="outline" className="font-mono">
            {servers.length} node(s) registered
          </Badge>
        }
      />

      {isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : (
        <div className="grid grid-cols-1 gap-5">
          {servers.map((srv) => {
            const memPct = Math.round((srv.memoryUsedGb / srv.memoryTotalGb) * 100)
            const diskPct = Math.round((srv.diskUsedGb / srv.diskTotalGb) * 100)
            return (
              <Card key={srv.id} className="overflow-hidden">
                <CardHeader className="flex-wrap">
                  <div className="flex items-center gap-2.5">
                    <Server className="h-4 w-4 text-primary" />
                    <CardTitle className="font-mono text-base">{srv.hostname}</CardTitle>
                    <StatusIndicator status={srv.status} />
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="healthy" className="font-mono">
                      <ShieldCheck className="h-3.5 w-3.5" />
                      Phase 9 · {srv.phase9ChecksPassed}/{srv.phase9ChecksTotal}
                    </Badge>
                    <Badge variant="outline" className="font-mono">
                      Docker {srv.dockerVersion}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5 text-sm">
                  <MetricTile icon={<Cpu className="h-4 w-4" />} label="CPU" value={`${srv.cpuPercent}%`} sub={`${srv.cpuCores} threads · ${srv.cpuModel}`} />
                  <MetricTile icon={<MemoryStick className="h-4 w-4" />} label="Memory" value={`${srv.memoryUsedGb} / ${srv.memoryTotalGb} GB`} sub={`${memPct}% utilized`} />
                  <MetricTile icon={<HardDrive className="h-4 w-4" />} label="Storage" value={`${srv.diskUsedGb} / ${srv.diskTotalGb} GB`} sub={`${diskPct}% utilized · alert at 85%`} />
                  <MetricTile icon={<Network className="h-4 w-4" />} label="Networking" value={srv.tailscaleIp} sub={`LAN ${srv.lanIp} · Tailscale active`} />
                  <MetricTile icon={<Thermometer className="h-4 w-4 text-status-healthy" />} label="CPU Temperature" value={srv.cpuTemperature == null ? 'Unavailable' : `${srv.cpuTemperature}°C`} sub="Live thermal reading" />
                  <MetricTile icon={<Zap className="h-4 w-4 text-status-healthy" />} label="Power / Battery" value={srv.power ?? 'Unknown'} sub={srv.batteryPercent == null ? 'Battery information unavailable' : `Battery ${srv.batteryPercent}%`} />
                </CardContent>
                <div className="border-t border-border bg-surface/40 px-5 py-3 flex flex-wrap gap-x-6 gap-y-1.5 font-mono text-xs text-muted-foreground">
                  <span>OS: {srv.os}</span>
                  <span>Kernel: {srv.kernel}</span>
                  <span>Arch: {srv.architecture}</span>
                  <span>Uptime: {formatUptime(srv.uptimeSeconds)}</span>
                  <span>Load: {srv.loadAverage.join(' / ')}</span>
                  <span>Containers: {srv.runningContainers}/{srv.totalContainers} running</span>
                  <span>CRL Renewal: {srv.crlExpiresInDays}d left</span>
                </div>
              </Card>
            )
          })}

          {/* External Deployment Targets (Phase 3) */}
          <ExternalServersSection />

          {/* Consolidated Volumes & Storage section */}
          <Card id="storage" className="overflow-hidden">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <HardDrive className="h-4 w-4 text-muted-foreground" />
                Volumes &amp; Protected Directories
              </CardTitle>
            </CardHeader>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Volume</th>
                    <th className="px-4 py-3">Mount Path</th>
                    <th className="px-4 py-3 text-right">Usage</th>
                    <th className="px-4 py-3 text-right">Policy</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {servers.flatMap((server) => server.volumes ?? []).map((v) => (
                    <tr key={v.name} className="hover:bg-accent/40 transition-colors">
                      <td className="px-4 py-3 font-mono font-medium text-foreground whitespace-nowrap">{v.name}</td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">{v.mount}</td>
                      <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-foreground whitespace-nowrap">{v.usage ?? 'Not measured'}</td>
                      <td className="px-4 py-3 text-right">
                        <Badge variant="default">{v.policy}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}
    </div>
  )
}

function MetricTile({
  icon,
  label,
  value,
  sub,
}: {
  icon: React.ReactNode
  label: string
  value: string
  sub: string
}) {
  return (
    <div className="rounded-lg border border-border bg-surface p-3.5 space-y-1">
      <div className="flex items-center gap-2 text-muted-foreground text-xs">
        {icon}
        <span>{label}</span>
      </div>
      <p className="font-mono text-base font-semibold text-foreground tabular-nums">{value}</p>
      <p className="text-xs text-muted-foreground truncate">{sub}</p>
    </div>
  )
}
