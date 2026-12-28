import { AlertTriangle, CheckCircle2, Loader2, ShieldAlert } from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

interface ConfirmActionDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  targetResource: string
  impactDescription: string
  backupStatus?: string
  backupStatusVariant?: 'healthy' | 'warning' | 'outline'
  safetyChecks?: { label: string; passed: boolean }[]
  confirmPhrase?: string
  confirmLabel?: string
  variant?: 'destructive' | 'warning'
  isPending?: boolean
  onConfirm: () => Promise<void> | void
}

export function ConfirmActionDialog({
  open,
  onOpenChange,
  title,
  targetResource,
  impactDescription,
  backupStatus,
  backupStatusVariant = 'healthy',
  safetyChecks,
  confirmPhrase,
  confirmLabel = 'Confirm',
  variant = 'destructive',
  isPending = false,
  onConfirm,
}: ConfirmActionDialogProps) {
  const [typed, setTyped] = useState('')

  const handleOpenChange = (next: boolean) => {
    if (!next) setTyped('')
    onOpenChange(next)
  }

  const allChecksPassed = !safetyChecks || safetyChecks.every((c) => c.passed)
  const phraseMatches = !confirmPhrase || typed.trim() === confirmPhrase
  const canSubmit = allChecksPassed && phraseMatches && !isPending

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <div className="flex items-center gap-2">
            {variant === 'destructive' ? (
              <ShieldAlert className="h-4 w-4 text-status-danger shrink-0" />
            ) : (
              <AlertTriangle className="h-4 w-4 text-status-warning shrink-0" />
            )}
            <DialogTitle>{title}</DialogTitle>
          </div>
          <DialogDescription>{impactDescription}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3 text-sm">
          <div className="rounded-lg border border-border bg-surface p-3 flex items-center justify-between gap-2">
            <span className="text-xs text-muted-foreground">Target resource</span>
            <span className="font-mono text-xs font-medium text-foreground truncate">{targetResource}</span>
          </div>

          {backupStatus && (
            <div className="rounded-lg border border-border bg-surface p-3 flex items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground">Backup status</span>
              <Badge variant={backupStatusVariant}>{backupStatus}</Badge>
            </div>
          )}

          {safetyChecks && safetyChecks.length > 0 && (
            <div className="rounded-lg border border-border bg-surface p-3 space-y-2">
              <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                Safety Preconditions
              </p>
              {safetyChecks.map((check) => (
                <div key={check.label} className="flex items-center gap-2 text-xs">
                  {check.passed ? (
                    <CheckCircle2 className="h-4 w-4 text-status-healthy shrink-0" />
                  ) : (
                    <AlertTriangle className="h-4 w-4 text-status-danger shrink-0" />
                  )}
                  <span className={check.passed ? 'text-foreground' : 'text-status-danger'}>{check.label}</span>
                </div>
              ))}
            </div>
          )}

          {confirmPhrase && (
            <div className="space-y-1.5">
              <label htmlFor="confirm-phrase-input" className="block text-xs text-muted-foreground">
                Type <span className="font-mono font-semibold text-foreground">{confirmPhrase}</span> to confirm:
              </label>
              <Input
                id="confirm-phrase-input"
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                placeholder={confirmPhrase}
                className="font-mono"
                autoComplete="off"
              />
            </div>
          )}

        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => handleOpenChange(false)} disabled={isPending}>
            Cancel
          </Button>
          <Button
            variant={variant === 'destructive' ? 'destructive' : 'default'}
            disabled={!canSubmit}
            onClick={async () => {
              await onConfirm()
              setTyped('')
            }}
          >
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
