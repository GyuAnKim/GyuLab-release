import { useQuery } from '@tanstack/react-query'
import { Copy, Pause, Play, RefreshCw } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { systemApi } from '@/api/system-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { SearchInput } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import type { LogEntry } from '@/types/domain'

export function LogsPage() {
  const [polling, setPolling] = useState(false)
  const [autoScroll, setAutoScroll] = useState(true)
  const [query, setQuery] = useState('')
  const [level, setLevel] = useState<'ALL' | LogEntry['level']>('ALL')
  const [service, setService] = useState<string>('ALL')
  const viewportRef = useRef<HTMLDivElement>(null)

  const { data: logs = [], isFetching, refetch } = useQuery({
    queryKey: ['logs', level, service, query],
    queryFn: () => systemApi.listLogs({ level, service, q: query }),
    refetchInterval: polling ? 5000 : false,
  })

  const services = useMemo(
    () => ['ALL', ...Array.from(new Set(logs.map((l) => l.service))).sort()],
    [logs],
  )

  useEffect(() => {
    if (autoScroll && viewportRef.current) {
      viewportRef.current.scrollTop = viewportRef.current.scrollHeight
    }
  }, [logs.length, autoScroll])

  return (
    <div className="space-y-5">
      <PageHeader
        title="Logs"
        badge={
          <Badge variant={polling ? 'healthy' : 'outline'} className="font-mono">
            {polling ? 'Live Polling (5s)' : 'Paused'}
          </Badge>
        }
        description="Read-only centralized log viewer. Remote shell and command execution are intentionally disabled."
        actions={
          <>
            <Button variant="outline" onClick={() => setPolling((s) => !s)}>
              {polling ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
              {polling ? 'Pause' : 'Auto-refresh'}
            </Button>
            <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>
              <RefreshCw className={cn('h-4 w-4', isFetching && 'animate-spin')} />
              Refresh
            </Button>
            <Button
              variant="outline"
              onClick={() => {
                const text = logs.map((l) => `${l.timestamp} [${l.level}] [${l.service}] ${l.message}`).join('\n')
                void navigator.clipboard?.writeText(text)
                toast.success('Copied visible logs')
              }}
            >
              <Copy className="h-4 w-4" />
              Copy
            </Button>
          </>
        }
      />

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2.5">
        <SearchInput value={query} onChange={setQuery} placeholder="Search log messages..." className="max-w-sm" />
        <Select
          aria-label="Filter by severity"
          value={level}
          onChange={(e) => setLevel(e.target.value as 'ALL' | LogEntry['level'])}
        >
          <option value="ALL">All levels</option>
          <option value="INFO">INFO</option>
          <option value="WARN">WARN</option>
          <option value="ERROR">ERROR</option>
          <option value="DEBUG">DEBUG</option>
        </Select>
        <Select
          aria-label="Filter by service"
          value={service}
          onChange={(e) => setService(e.target.value)}
          className="font-mono"
        >
          {services.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
        <label className="flex items-center gap-2 text-sm text-muted-foreground cursor-pointer ml-auto select-none">
          <input
            type="checkbox"
            checked={autoScroll}
            onChange={(e) => setAutoScroll(e.target.checked)}
          />
          Auto-scroll
        </label>
      </div>

      <Card className="overflow-hidden border-border-strong bg-[#070709]">
        <div
          ref={viewportRef}
          className="h-[480px] overflow-auto overscroll-contain p-4 font-mono text-xs leading-relaxed text-zinc-300 space-y-1.5"
        >
          {logs.length === 0 ? (
            <p className="text-zinc-500">No log lines available. Connect GET /api/v1/logs on the FastAPI backend.</p>
          ) : (
            logs.map((log) => (
              <div key={log.id} className="flex gap-3 whitespace-nowrap">
                <span className="text-zinc-500 shrink-0">
                  {new Date(log.timestamp).toLocaleTimeString('en-GB', { hour12: false })}
                </span>
                <span
                  className={cn(
                    'w-12 shrink-0 font-semibold',
                    log.level === 'ERROR'
                      ? 'text-red-400'
                      : log.level === 'WARN'
                        ? 'text-amber-400'
                        : log.level === 'DEBUG'
                          ? 'text-zinc-400'
                          : 'text-blue-400',
                  )}
                >
                  {log.level}
                </span>
                <span className="text-zinc-400 shrink-0">[{log.service}]</span>
                <span>{log.message}</span>
              </div>
            ))
          )}
        </div>
        <div className="flex items-center justify-between border-t border-zinc-800/80 bg-[#0b0b0f] px-4 py-2 font-mono text-xs text-zinc-400">
          <span>{logs.length} line(s) visible</span>
          <span>Source: /api/v1/logs</span>
        </div>
      </Card>
    </div>
  )
}
