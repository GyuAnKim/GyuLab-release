import { useQuery } from '@tanstack/react-query'
import { systemApi } from '@/api/system-client'
import { CheckCircle2, Clock, Copy, Shield, ShieldCheck, Terminal } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { PageHeader } from '@/components/ui/page-header'
import { StatusIndicator } from '@/components/ui/status-indicator'

const cliCommands = [
  { label: 'Refresh Root CA CRL (30-day manual cycle)', cmd: 'sudo /srv/scripts/gyulab-refresh-crl' },
  { label: 'Check database bridge connection status', cmd: 'sudo gyulab-db connection-status myproject' },
  { label: 'Create verified database backup', cmd: 'sudo gyulab-db backup myproject postgres' },
  { label: 'Recover soft-deleted database', cmd: 'sudo gyulab-db recover-deleted <deletion-id>' },
]

export function SecurityPage() {
  const { data: securityChecks = [] } = useQuery({ queryKey: ['security-checks'], queryFn: systemApi.listSecurityChecks })
  const crl = securityChecks.find((c) => c.name.includes('CRL'))
  return (
    <div className="space-y-5">
      <PageHeader
        title="Security"
        description="Firewall posture, Tailscale mesh status, Root CA certificate & CRL lifecycle, and Phase 9 checks."
        badge={
          <Badge variant="healthy" className="font-mono">
            <ShieldCheck className="h-3.5 w-3.5" />
            Live security checks
          </Badge>
        }
      />

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Shield className="h-4 w-4 text-status-healthy" />
            <span>Firewall &amp; Mesh</span>
          </div>
          <p className="text-base font-semibold text-foreground">Protected</p>
          <p className="text-xs text-muted-foreground">UFW active · Tailscale-only exposure</p>
        </Card>
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Clock className="h-4 w-4 text-status-warning" />
            <span>CRL Next Update</span>
          </div>
          <p className="font-mono text-base font-semibold text-foreground">{crl?.detail ?? 'Checking…'}</p>
          <p className="text-xs text-muted-foreground font-mono">sudo /srv/scripts/gyulab-refresh-crl</p>
        </Card>
        <Card className="p-4 space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <CheckCircle2 className="h-4 w-4 text-primary" />
            <span>Auth Policy</span>
          </div>
          <p className="text-base font-semibold text-foreground">Backend RBAC</p>
          <p className="text-xs text-muted-foreground">Public registration disabled · API enforcement</p>
        </Card>
      </div>

      <Card className="overflow-hidden">
        <CardHeader>
          <CardTitle>Infrastructure Security Checks</CardTitle>
        </CardHeader>
        <div className="divide-y divide-border">
          {securityChecks.map((check) => (
            <div key={check.name} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-sm">
              <div className="space-y-0.5 min-w-0">
                <p className="font-medium text-foreground">{check.name}</p>
                <p className="text-xs text-muted-foreground">{check.detail}</p>
              </div>
              <StatusIndicator status={check.status} />
            </div>
          ))}
        </div>
      </Card>

      <Card className="overflow-hidden">
        <CardHeader className="flex-wrap">
          <CardTitle className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-muted-foreground" />
            Manual Operations CLI Quick Reference
          </CardTitle>
          <Badge variant="outline" className="font-mono">
            Copy only · No remote shell
          </Badge>
        </CardHeader>
        <div className="divide-y divide-border">
          {cliCommands.map((item) => (
            <div key={item.cmd} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
              <div className="min-w-0 space-y-0.5">
                <p className="text-muted-foreground text-xs">{item.label}</p>
                <p className="font-mono text-xs text-foreground">{item.cmd}</p>
              </div>
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  void navigator.clipboard?.writeText(item.cmd)
                  toast.success('Copied CLI command')
                }}
              >
                <Copy className="h-3.5 w-3.5" />
                Copy
              </Button>
            </div>
          ))}
        </div>
      </Card>

      <Card>
        <CardContent className="text-xs text-muted-foreground space-y-1 leading-relaxed">
          <p className="text-sm font-medium text-foreground">Backend Security Boundary Notice</p>
          <p>
            No CA passphrases, SSH keys, or database credentials are stored in this frontend. CRL renewal remains strictly manual, and future FastAPI endpoints must independently enforce authentication, authorization, ownership checks, and audit logging.
          </p>
        </CardContent>
      </Card>
    </div>
  )
}
