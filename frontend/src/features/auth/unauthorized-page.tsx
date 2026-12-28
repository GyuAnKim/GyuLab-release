import { ArrowLeft, ShieldOff } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { ROLE_LABELS } from '@/lib/permissions'
import { useAuthStore } from '@/stores/auth-store'

export function UnauthorizedPage() {
  const user = useAuthStore((s) => s.session?.user ?? null)
  const location = useLocation()
  const state = location.state as { from?: string; requiredPermission?: string } | null

  return (
    <div className="flex min-h-[60vh] items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardContent className="p-6 text-center space-y-4">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-md border border-status-danger/30 bg-status-danger/10 text-status-danger">
            <ShieldOff className="h-5 w-5" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-center gap-2">
              <h1 className="text-base font-semibold text-foreground">Access Denied</h1>
              <Badge variant="danger" className="font-mono text-[10px]">
                403
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground leading-relaxed">
              Your current role does not have permission to view this resource.
              {state?.from ? (
                <>
                  {' '}
                  Requested path: <span className="font-mono text-foreground">{state.from}</span>
                </>
              ) : null}
            </p>
          </div>

          <div className="rounded-md border border-border bg-surface p-3 text-left text-xs space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Signed-in role</span>
              <span className="font-medium text-foreground">{user ? ROLE_LABELS[user.role] : 'Guest'}</span>
            </div>
            {state?.requiredPermission && (
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Required permission</span>
                <span className="font-mono text-[11px] text-status-danger">{state.requiredPermission}</span>
              </div>
            )}
          </div>

          <div className="flex items-center justify-center gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/">
                <ArrowLeft className="h-3.5 w-3.5" />
                Back to Overview
              </Link>
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
