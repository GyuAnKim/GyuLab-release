import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Toaster } from 'sonner'
import { useEffect, useState } from 'react'
import { authApi, usersApi } from '@/api/auth-client'
import { useAuthStore } from '@/stores/auth-store'
import { useUIStore } from '@/stores/ui-store'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

export function AppProviders({ children }: { children: React.ReactNode }) {
  const theme = useUIStore((s) => s.theme)
  const session = useAuthStore((s) => s.session)
  const initialized = useAuthStore((s) => s.isInitialized)
  useEffect(() => {
    let active = true
    void authApi.getSession().then((value) => {
      if (active) useAuthStore.getState().setSession(value)
    }).catch(() => {
      if (active) useAuthStore.getState().clearSession()
    })
    return () => { active = false }
  }, [])
  useEffect(() => {
    queryClient.clear()
    if (session?.user.role === 'admin' && !session.user.mustChangePassword) {
      void usersApi.listUsers().then((users) => {
        if (useAuthStore.getState().session?.user.id === session.user.id) useAuthStore.getState().setUsers(users)
      }).catch(() => {})
    }
  }, [session?.user.id, session?.user.role, session?.user.mustChangePassword])

  return (
    <QueryClientProvider client={queryClient}>
      {!initialized ? <div className="min-h-screen grid place-items-center text-sm text-muted-foreground">Connecting to GyuLab…</div> : session?.user.mustChangePassword ? <PasswordChange /> : children}
      <Toaster
        theme={theme}
        position="bottom-right"
        toastOptions={{
          className: 'font-sans text-sm border border-border bg-popover text-popover-foreground shadow-lg',
        }}
      />
    </QueryClientProvider>
  )
}

function PasswordChange() {
  const minimum = useAuthStore((s) => s.session?.user.mfaEnabled) ? 8 : 12
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await authApi.changePassword(current, next)
      useAuthStore.getState().setSession(await authApi.getSession())
    } catch (err) { setError(err instanceof Error ? err.message : 'Password change failed') }
    finally { setCurrent(''); setNext(''); setBusy(false) }
  }
  return <div className="min-h-screen grid place-items-center p-5"><form onSubmit={(event) => void submit(event)} className="w-full max-w-sm rounded-lg border border-border bg-card p-5 space-y-4"><h1 className="font-semibold text-lg">Change temporary password</h1><p className="text-sm text-muted-foreground">Choose a new password before accessing your projects.</p><input className="w-full border border-border rounded p-2" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required placeholder="Temporary password"/><input className="w-full border border-border rounded p-2" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required minLength={minimum} placeholder={`New password (${minimum}+ characters)`}/>{error && <p className="text-sm text-status-danger" role="alert">{error}</p>}<button className="bg-primary text-primary-foreground rounded px-4 py-2" disabled={busy}>Update password</button><button type="button" className="px-3 text-sm" onClick={() => void authApi.logout().finally(() => useAuthStore.getState().clearSession())}>Sign out</button></form></div>
}

