import { useQuery } from '@tanstack/react-query'
import { Pause, Play } from 'lucide-react'
import { useState } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { resourcesApi } from '@/api/resources-client'
import { systemApi } from '@/api/system-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { PageHeader } from '@/components/ui/page-header'
import { cn } from '@/lib/utils'
import type { MetricPoint, TimeRange } from '@/types/domain'

const ranges: TimeRange[] = ['1h', '6h', '24h', '7d']

export function MonitoringPage() {
  const [range, setRange] = useState<TimeRange>('1h')
  const [live, setLive] = useState(false)

  const { data: series = [], error: metricsError, refetch: refetchMetrics } = useQuery({
    queryKey: ['monitoring-metrics', range],
    queryFn: () => systemApi.getMetrics(range),
    refetchInterval: live ? 15_000 : false,
  })

  const { data: containers = [], error: containersError, refetch: refetchContainers } = useQuery({
    queryKey: ['containers'],
    queryFn: resourcesApi.listContainers,
    refetchInterval: live ? 15_000 : false,
  })

  const containerMemData = containers
    .filter((c) => c.state === 'running' || c.state === 'degraded')
    .slice(0, 8)
    .map((c) => ({ name: c.name.replace('gyulab-', ''), memoryMb: c.memoryMb, cpu: c.cpuPercent }))

  return (
    <div className="space-y-5">
      <PageHeader
        title="Monitoring"
        badge={
          <Badge variant={live ? 'healthy' : 'outline'} className="font-mono">
            {live ? 'Auto-refresh (15s)' : 'Snapshot'}
          </Badge>
        }
        description="Historical CPU, memory, disk, network traffic, and container resource consumption."
        actions={
          <>
            <div className="flex h-9 items-center gap-1 rounded-lg border border-border bg-surface p-1">
              {ranges.map((tr) => (
                <button
                  key={tr}
                  type="button"
                  onClick={() => setRange(tr)}
                  className={cn(
                    'h-7 rounded-md px-2.5 font-mono text-xs transition-colors cursor-pointer',
                    range === tr ? 'bg-card text-foreground shadow-2xs border border-border' : 'text-muted-foreground hover:text-foreground border border-transparent',
                  )}
                >
                  {tr}
                </button>
              ))}
            </div>
            <Button variant="outline" onClick={() => setLive((v) => !v)}>
              {live ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
              {live ? 'Pause' : 'Live (15s)'}
            </Button>
          </>
        }
      />

      {(metricsError || containersError) && (
        <Card className="p-4 flex flex-wrap items-center gap-3">
          <p role="alert" className="text-sm text-status-danger">
            {metricsError?.message ?? containersError?.message ?? 'Monitoring data unavailable'}
          </p>
          <Button variant="outline" onClick={() => { void refetchMetrics(); void refetchContainers() }}>Retry</Button>
        </Card>
      )}
      {!metricsError && series.length === 0 && (
        <p className="text-sm text-muted-foreground">No recorded metrics yet. The collector records samples once per minute.</p>
      )}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <ChartCard title="CPU Utilization (%)" data={series} dataKey="cpu" color="#3b82f6" unit="%" />
        <ChartCard title="Memory Utilization (%)" data={series} dataKey="memory" color="#22c55e" unit="%" />
        <ChartCard title="Network RX (Mbps)" data={series} dataKey="netInMbps" color="#6366f1" unit=" Mbps" maxDomain={20} />
        <ChartCard title="Network TX (Mbps)" data={series} dataKey="netOutMbps" color="#a1a1aa" unit=" Mbps" maxDomain={16} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Container Memory Footprint (MB)</CardTitle>
          <Badge variant="outline" className="font-mono">
            Top running containers
          </Badge>
        </CardHeader>
        <CardContent className="h-[240px]">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={containerMemData} margin={{ top: 4, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="name" tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }} axisLine={false} tickLine={false} />
              <YAxis tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }} axisLine={false} tickLine={false} />
              <Tooltip
                contentStyle={{
                  backgroundColor: 'var(--popover)',
                  border: '1px solid var(--border-strong)',
                  borderRadius: '8px',
                  fontSize: '12px',
                }}
              />
              <Bar dataKey="memoryMb" name="Memory (MB)" fill="#3b82f6" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </CardContent>
      </Card>
    </div>
  )
}

function ChartCard({
  title,
  data,
  dataKey,
  color,
  unit,
  maxDomain = 100,
}: {
  title: string
  data: MetricPoint[]
  dataKey: keyof Pick<MetricPoint, 'cpu' | 'memory' | 'disk' | 'netInMbps' | 'netOutMbps'>
  color: string
  unit: string
  maxDomain?: number
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="h-[200px]">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
            <XAxis dataKey="time" tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }} axisLine={false} tickLine={false} />
            <YAxis domain={[0, maxDomain]} tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }} axisLine={false} tickLine={false} />
            <Tooltip
              formatter={(v) => [`${String(v)}${unit}`, title]}
              contentStyle={{
                backgroundColor: 'var(--popover)',
                border: '1px solid var(--border-strong)',
                borderRadius: '8px',
                fontSize: '12px',
              }}
            />
            <Area type="monotone" dataKey={dataKey} stroke={color} strokeWidth={1.75} fill={color} fillOpacity={0.14} />
          </AreaChart>
        </ResponsiveContainer>
      </CardContent>
    </Card>
  )
}
