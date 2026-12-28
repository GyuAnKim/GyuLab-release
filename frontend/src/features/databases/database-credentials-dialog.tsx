import {
  AlertCircle,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  ShieldCheck,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { DB_ADMIN_TOOLS } from '@/lib/db-admin-links'
import { resourcesApi } from '@/api/resources-client'
import type { DatabaseEngine } from '@/types/domain'

export interface DatabaseCredentialTarget {
  databaseId: string
  projectName: string
  engine: DatabaseEngine
  version: string
  databaseName: string
  host: string
  port: number
  envPrefix: 'GYULAB_POSTGRES_' | 'GYULAB_MYSQL_' | 'GYULAB_MONGODB_'
  networkName: string
}

const AUTO_HIDE_SECONDS = 20

export function DatabaseCredentialsDialog({
  open,
  onOpenChange,
  target,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  target: DatabaseCredentialTarget | null
}) {
  const [stepUpPassword, setStepUpPassword] = useState('')
  const [reauthError, setReauthError] = useState<string | null>(null)
  const [revealed, setRevealed] = useState(false)
  const [credentials, setCredentials] = useState<{ username: string; password: string; url: string } | null>(null)
  const [loading, setLoading] = useState(false)
  const [secondsLeft, setSecondsLeft] = useState(AUTO_HIDE_SECONDS)

  useEffect(() => {
    if (!open) {
      setRevealed(false)
      setCredentials(null)
      setStepUpPassword('')
      setReauthError(null)
      setSecondsLeft(AUTO_HIDE_SECONDS)
    }
  }, [open])

  useEffect(() => {
    if (!revealed) return
    const timer = window.setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          setRevealed(false)
      setCredentials(null)
          setStepUpPassword('')
          return AUTO_HIDE_SECONDS
        }
        return prev - 1
      })
    }, 1000)
    return () => window.clearInterval(timer)
  }, [revealed])

  if (!target) return null

  const adminTool = DB_ADMIN_TOOLS[target.engine]
  const creds = credentials ?? { username: '', password: '', url: '' }

  const handleReveal = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!stepUpPassword) { setReauthError('Enter your account password to continue.'); return }
    setLoading(true); setReauthError(null)
    try {
      const values = await resourcesApi.revealCredentials(target.databaseId, stepUpPassword)
      setCredentials(values); setSecondsLeft(AUTO_HIDE_SECONDS); setRevealed(true)
    } catch (error) { setReauthError(error instanceof Error ? error.message : 'Re-authentication failed') }
    finally { setStepUpPassword(''); setLoading(false) }
  }

  const copyValue = (label: string, value: string) => {
    void navigator.clipboard?.writeText(value)
    toast.success(`${label} copied`)
  }

  const envSnippet = [
    `${target.envPrefix}HOST=${target.host}`,
    `${target.envPrefix}PORT=${target.port}`,
    `${target.envPrefix}DATABASE=${target.databaseName}`,
    `${target.envPrefix}USERNAME=${creds.username}`,
    `${target.envPrefix}PASSWORD=${creds.password}`,
    `${target.envPrefix}URL=${creds.url}`,
  ].join('\n')

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2">
            <KeyRound className="h-4 w-4 text-primary shrink-0" />
            <DialogTitle className="font-mono">
              {target.projectName} / {target.engine}
            </DialogTitle>
            <Badge variant="outline" className="font-mono text-[10px]">
              {target.engine} {target.version}
            </Badge>
          </div>
          <DialogDescription>
            Connection details and protected credentials. Re-authentication is required before revealing values.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3 text-xs">
          {/* Basic connection info */}
          <div className="rounded-md border border-border bg-surface p-3 grid grid-cols-2 gap-2 font-mono text-[11px]">
            <div>
              <span className="block text-[10px] text-muted-foreground font-sans">Host</span>
              <span className="text-foreground">{target.host}</span>
            </div>
            <div>
              <span className="block text-[10px] text-muted-foreground font-sans">Port</span>
              <span className="text-foreground">{target.port}</span>
            </div>
            <div>
              <span className="block text-[10px] text-muted-foreground font-sans">Database</span>
              <span className="text-foreground">{target.databaseName}</span>
            </div>
            <div>
              <span className="block text-[10px] text-muted-foreground font-sans">Isolated Bridge</span>
              <span className="text-foreground truncate block" title={target.networkName}>
                {target.networkName}
              </span>
            </div>
          </div>

          {/* Web Admin Link */}
          <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-surface px-3 py-2">
            <div className="min-w-0">
              <p className="font-medium text-foreground">{adminTool.label} Web Console</p>
              <p className="font-mono text-[10px] text-muted-foreground truncate">{adminTool.url}</p>
            </div>
            <Button size="sm" variant="outline" asChild>
              <a
                href={adminTool.url}
                target="_blank"
                rel="noopener noreferrer"
                title={adminTool.description}
              >
                Open
                <ExternalLink className="h-3 w-3" />
              </a>
            </Button>
          </div>

          {/* Masked vs Step-up Revealed Credentials */}
          {!revealed ? (
            <form onSubmit={(e) => void handleReveal(e)} className="rounded-md border border-border bg-card p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 font-medium text-foreground">
                  <Lock className="h-3.5 w-3.5 text-status-warning" />
                  Credentials masked
                </span>
                <Badge variant="warning" className="font-mono text-[10px]">
                  Step-up Auth
                </Badge>
              </div>
              <p className="text-[11px] text-muted-foreground">
                Enter your account password to reveal the credentials for {AUTO_HIDE_SECONDS}s.
              </p>
              <div className="flex items-center gap-2">
                <Input
                  type="password"
                  value={stepUpPassword}
                  onChange={(e) => setStepUpPassword(e.target.value)}
                  placeholder="Account password..."
                  autoComplete="current-password"
                />
                <Button type="submit" size="sm" disabled={loading}>
                  <Eye className="h-3.5 w-3.5" />
                  Reveal
                </Button>
              </div>
              {reauthError && (
                <div className="flex items-center gap-1.5 text-[11px] text-status-danger">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>{reauthError}</span>
                </div>
              )}
            </form>
          ) : (
            <div className="rounded-md border border-primary/35 bg-primary/[0.04] p-3 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-medium text-foreground">
                  <ShieldCheck className="h-3.5 w-3.5 text-status-healthy" />
                  Credentials Revealed
                </span>
                <div className="flex items-center gap-2">
                  <Badge variant="info" className="font-mono text-[10px] tabular-nums">
                    Auto-hide {secondsLeft}s
                  </Badge>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => {
                      setRevealed(false)
      setCredentials(null)
                      setStepUpPassword('')
                    }}
                  >
                    <EyeOff className="h-3 w-3" />
                    Hide
                  </Button>
                </div>
              </div>

              <CredentialField label={`${target.envPrefix}USERNAME`} value={creds.username} onCopy={copyValue} />
              <CredentialField label={`${target.envPrefix}PASSWORD`} value={creds.password} onCopy={copyValue} />
              <CredentialField label={`${target.envPrefix}URL`} value={creds.url} onCopy={copyValue} />

              <div className="pt-1 flex items-center justify-between gap-2">
                <span className="text-[10px] text-muted-foreground">
                  Not real credentials · Audit event recorded (simulated)
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7 text-[11px]"
                  onClick={() => copyValue('.env snippet', envSnippet)}
                >
                  <Copy className="h-3 w-3" />
                  Copy .env
                </Button>
              </div>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function CredentialField({
  label,
  value,
  onCopy,
}: {
  label: string
  value: string
  onCopy: (label: string, value: string) => void
}) {
  return (
    <div className="flex items-start justify-between gap-2 rounded border border-border bg-background px-2.5 py-2 min-w-0">
      <div className="min-w-0 flex-1">
        <p className="font-mono text-[10px] text-muted-foreground">{label}</p>
        <p className="font-mono text-[11px] text-foreground break-all leading-relaxed">{value}</p>
      </div>
      <Button
        size="icon-sm"
        variant="ghost"
        className="shrink-0"
        aria-label={`Copy ${label}`}
        onClick={() => onCopy(label, value)}
      >
        <Copy className="h-3 w-3" />
      </Button>
    </div>
  )
}
