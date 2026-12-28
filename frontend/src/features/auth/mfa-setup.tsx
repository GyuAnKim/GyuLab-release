import type { MfaSetup } from '@/types/auth'

export function MfaSetupInstructions({ setup }: { setup: MfaSetup }) {
  return (
    <div className="space-y-3 rounded-lg border border-border p-3">
      <p className="text-xs text-muted-foreground">
        Add a time-based account in your authenticator app and scan this QR code.
      </p>
      <img src={setup.qrDataUrl} alt="Authenticator enrollment QR code" className="mx-auto h-48 w-48 rounded bg-white p-2" />
      <div className="space-y-1">
        <p className="text-xs text-muted-foreground">Manual setup key (keep private)</p>
        <code className="block select-all break-all rounded border border-border p-2 text-xs">{setup.secret}</code>
      </div>
      <p className="text-xs text-muted-foreground">Enter a code from the new account before setup expires.</p>
    </div>
  )
}
