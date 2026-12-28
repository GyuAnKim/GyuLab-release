import { useState } from 'react'
import { authApi } from '@/api/auth-client'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { MfaSetupInstructions } from '@/features/auth/mfa-setup'
import { useAuthStore } from '@/stores/auth-store'
import type { MfaSetup } from '@/types/auth'
import { toast } from 'sonner'

export function MfaSettings() {
  const enabled = useAuthStore((s) => s.session?.user.mfaEnabled ?? false)
  const setSession = useAuthStore((s) => s.setSession)
  const [mode, setMode] = useState<'setup' | 'disable' | null>(null)
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [setup, setSetup] = useState<{ challengeId: string; mfaSetup: MfaSetup } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  function reset() {
    setMode(null)
    setPassword('')
    setCode('')
    setSetup(null)
    setError('')
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setLoading(true)
    setError('')
    try {
      if (setup) {
        setSession(await authApi.enableMfa({ challengeId: setup.challengeId, code }))
        reset()
        toast.success('Authenticator registered')
      } else if (mode === 'disable') {
        setSession(await authApi.disableMfa(password, code))
        reset()
        toast.success('Two-factor authentication disabled')
      } else {
        setSetup(await authApi.setupMfa(password, code))
        setPassword('')
        setCode('')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'MFA request failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <Card>
      <CardHeader><CardTitle>Two-Factor Authentication</CardTitle></CardHeader>
      <CardContent className="space-y-3 text-sm">
        <p className="text-muted-foreground">Authenticator app · {enabled ? 'Enabled' : 'Disabled'}</p>
        {!mode ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setMode('setup')}>{enabled ? 'Change authenticator' : 'Enable MFA'}</Button>
            {enabled && <Button variant="outline" onClick={() => setMode('disable')}>Disable MFA</Button>}
          </div>
        ) : (
          <form className="space-y-3 max-w-sm" onSubmit={(event) => void submit(event)}>
            {setup ? <MfaSetupInstructions setup={setup.mfaSetup} /> : (
              <label className="block space-y-1">
                <span>Current password</span>
                <Input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} />
              </label>
            )}
            {(enabled || setup) && (
              <label className="block space-y-1">
                <span>{setup ? 'New authenticator code' : 'Current authenticator code'}</span>
                <Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" required value={code}
                  onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, 6))} />
              </label>
            )}
            {mode === 'disable' && <p className="text-xs text-muted-foreground">Disabling MFA requires a password of at least 12 characters.</p>}
            {enabled && !setup && <p className="text-xs text-muted-foreground">If the current code was used to sign in, wait for the next code.</p>}
            {error && <p role="alert" className="text-status-danger text-xs">{error}</p>}
            <div className="flex gap-2">
              <Button type="button" variant="outline" disabled={loading} onClick={reset}>Cancel</Button>
              <Button type="submit" disabled={loading}>{setup ? 'Verify and enable' : mode === 'disable' ? 'Confirm disabling' : 'Continue'}</Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  )
}
