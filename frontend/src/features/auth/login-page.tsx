import { AlertCircle, KeyRound, Loader2, Lock, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { authApi } from '@/api/auth-client'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ROLE_LABELS } from '@/lib/permissions'
import { isDeveloperPortal, siteConfig } from '@/lib/site-config'
import { useAuthStore } from '@/stores/auth-store'
import { MfaSetupInstructions } from './mfa-setup'
import type { MfaSetup } from '@/types/auth'

export function LoginPage() {
  const developerPortal = isDeveloperPortal()
  const navigate = useNavigate()
  const location = useLocation()
  const session = useAuthStore((s) => s.session)
  const sessionExpired = useAuthStore((s) => s.sessionExpired)
  const setSession = useAuthStore((s) => s.setSession)

  const redirectTo = (location.state as { from?: string } | null)?.from ?? '/'

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [mfaChallengeId, setMfaChallengeId] = useState<string | null>(null)
  const [mfaSetup, setMfaSetup] = useState<MfaSetup | null>(null)
  const [mfaCode, setMfaCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  if (session) {
    return <Navigate to={redirectTo} replace />
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      const res = await authApi.login({ email, password })
      if (res.requiresMfa && res.challengeId) {
        setMfaChallengeId(res.challengeId)
        setMfaSetup(res.mfaSetup ?? null)
        setPassword('')
        setMfaCode('')
      } else if (res.session) {
        setSession(res.session)
        toast.success(`Signed in as ${ROLE_LABELS[res.session.user.role]}`)
        navigate(redirectTo, { replace: true })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
    } finally {
      setLoading(false)
    }
  }

  const handleVerifyMfa = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!mfaChallengeId) return
    setError(null)
    setLoading(true)
    try {
      const verifiedSession = await authApi.verifyMfa({ challengeId: mfaChallengeId, code: mfaCode })
      setSession(verifiedSession)
      toast.success(`Signed in as ${ROLE_LABELS[verifiedSession.user.role]}`)
      navigate(redirectTo, { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'MFA verification failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen w-full bg-background text-foreground flex flex-col items-center justify-center p-4">
      <div className="w-full max-w-[400px] space-y-5">
        <div className="flex flex-col items-center text-center gap-2">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-primary/40 bg-primary/15 text-primary font-mono text-base font-semibold">
            G
          </div>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-foreground">{developerPortal ? 'GyuLab Developer Portal' : 'GyuLab Console'}</h1>
            <p className="text-xs text-muted-foreground font-mono">{developerPortal ? 'project workspace · developer access' : 'private-cloud · management'}</p>
          </div>
        </div>

        {sessionExpired && (
          <div className="rounded-lg border border-status-warning/40 bg-status-warning/10 px-3.5 py-2.5 flex items-start gap-2 text-xs text-status-warning">
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
            <div>
              <p className="font-medium">Session expired</p>
              <p className="text-muted-foreground">Please sign in again to continue managing GyuLab.</p>
            </div>
          </div>
        )}

        <Card>
          <CardContent className="p-6 space-y-4">
            {!mfaChallengeId ? (
              <form onSubmit={(e) => void handleLogin(e)} className="space-y-4 text-sm">
                <div className="space-y-1.5">
                  <label htmlFor="login-email" className="block text-xs font-medium text-foreground">
                    Email
                  </label>
                  <Input
                    id="login-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder={`you@${siteConfig.internalDomain}`}
                    className="font-mono"
                    autoComplete="username"
                    required
                  />
                </div>

                <div className="space-y-1.5">
                  <label htmlFor="login-password" className="block text-xs font-medium text-foreground">
                    Password
                  </label>
                  <Input
                    id="login-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    autoComplete="current-password"
                    required
                  />
                </div>

                {error && (
                  <div className="rounded-lg border border-status-danger/40 bg-status-danger/10 px-3 py-2 flex items-start gap-2 text-xs text-status-danger">
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                    <span>{error}</span>
                  </div>
                )}

                <Button type="submit" className="w-full" disabled={loading}>
                  {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lock className="h-4 w-4" />}
                  Sign in
                </Button>
              </form>
            ) : (
              <form onSubmit={(e) => void handleVerifyMfa(e)} className="space-y-4 text-sm">
                <div className="flex items-start gap-2.5 rounded-lg border border-primary/30 bg-primary/5 p-3">
                  <KeyRound className="h-4 w-4 text-primary shrink-0 mt-0.5" />
                  <div className="space-y-0.5">
                    <p className="font-medium text-foreground">{mfaSetup ? 'Set up Two-Factor Authentication' : 'Two-Factor Verification'}</p>
                    <p className="text-xs text-muted-foreground">
                      {mfaSetup ? 'Register an authenticator to finish signing in.' : 'Enter the 6-digit verification code from your authenticator app.'}
                    </p>
                  </div>
                </div>
                {mfaSetup && <MfaSetupInstructions setup={mfaSetup} />}

                <div className="space-y-1.5">
                  <label htmlFor="mfa-code" className="block text-xs font-medium text-foreground">
                    6-digit code
                  </label>
                  <Input
                    id="mfa-code"
                    value={mfaCode}
                    onChange={(e) => setMfaCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    placeholder="123456"
                    className="font-mono tracking-[0.35em] text-center text-base"
                    inputMode="numeric"
                    maxLength={6}
                    autoFocus
                    required
                  />
                </div>

                {error && (
                  <div className="rounded-lg border border-status-danger/40 bg-status-danger/10 px-3 py-2 flex items-start gap-2 text-xs text-status-danger">
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                    <span>{error}</span>
                  </div>
                )}

                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    className="flex-1"
                    onClick={() => {
                      setMfaChallengeId(null)
                      setMfaSetup(null)
                      setError(null)
                    }}
                  >
                    Back
                  </Button>
                  <Button type="submit" className="flex-1" disabled={loading || mfaCode.length !== 6}>
                    {loading && <Loader2 className="h-4 w-4 animate-spin" />}
                    Verify
                  </Button>
                </div>
              </form>
            )}

            <div className="border-t border-border pt-3 flex items-start gap-2 text-xs text-muted-foreground">
              <ShieldCheck className="h-4 w-4 shrink-0 mt-0.5 text-muted-foreground" />
              <span>
                Public registration is disabled. Accounts are provisioned by an administrator only.
              </span>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
