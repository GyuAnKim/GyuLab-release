import {
  Calendar,
  Copy,
  Moon,
  Plus,
  Server,
  Sun,
  Trash2,
  UserCheck,
  UserX,
  Users,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { usersApi } from '@/api/auth-client'
import { toast } from 'sonner'
import { PermissionGuard } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { ROLE_LABELS } from '@/lib/permissions'
import { siteConfig } from '@/lib/site-config'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/auth-store'
import { useUIStore } from '@/stores/ui-store'
import type { AuthUser } from '@/types/auth'
import { MfaSettings } from './mfa-settings'
import { SlackAlertSettings } from './slack-alert-settings'

function toDateInputValue(daysFromNow: number): string {
  const d = new Date(Date.now() + daysFromNow * 86400 * 1000)
  const yyyy = d.getFullYear()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${yyyy}-${mm}-${dd}`
}

export function SettingsPage() {
  const theme = useUIStore((s) => s.theme)
  const setTheme = useUIStore((s) => s.setTheme)

  const [addOpen, setAddOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<AuthUser | null>(null)

  const users = useAuthStore((s) => s.users)
  const assignments = useAuthStore((s) => s.projectAssignments)
  const setUsers = useAuthStore((s) => s.setUsers)
  const { data: ALL_PROJECTS = [], isError: projectAccessError, refetch: refreshAssignable } = useQuery({ queryKey: ['assignable-projects'], queryFn: usersApi.listAssignableProjects, retry: false })
  const refreshUsers = async () => setUsers(await usersApi.listUsers())
  useEffect(() => {
    void usersApi.listUsers().then(setUsers).catch((e: Error) => toast.error(e.message))
  }, [setUsers])

  const toggleProject = async (userId: string, projectName: string) => {
    const current = assignments[userId] ?? []
    try { await usersApi.setProjectAccess(userId, projectName, !current.includes(projectName)); await refreshUsers(); toast.success('Updated project access') }
    catch (error) { toast.error(error instanceof Error ? error.message : 'Access update failed'); void refreshAssignable() }
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Settings"
        description="Appearance, alert webhooks, user accounts, and backend integration status."
      />

      <MfaSettings />
      {/* Appearance */}
      <Card>
        <CardHeader>
          <CardTitle>Appearance</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 text-sm">
          <div>
            <p className="font-medium text-foreground">Color Theme</p>
            <p className="text-xs text-muted-foreground">Dark mode is the default console experience.</p>
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant={theme === 'dark' ? 'default' : 'outline'} onClick={() => setTheme('dark')}>
              <Moon className="h-3.5 w-3.5" />
              Dark
            </Button>
            <Button size="sm" variant={theme === 'light' ? 'default' : 'outline'} onClick={() => setTheme('light')}>
              <Sun className="h-3.5 w-3.5" />
              Light
            </Button>
          </div>
        </CardContent>
      </Card>

      <PermissionGuard permission="settings:manage">
        <SlackAlertSettings />
      </PermissionGuard>

      {/* API Mode & Application Info */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Server className="h-4 w-4 text-muted-foreground" />
            Platform &amp; API Configuration
          </CardTitle>
          <Badge variant="outline" className="font-mono">
            LIVE API
          </Badge>
        </CardHeader>
        <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
          <div className="rounded-lg border border-border bg-surface p-3.5 space-y-0.5">
            <span className="text-xs text-muted-foreground">Frontend Stack</span>
            <p className="font-mono text-xs text-foreground">React 19 · Vite 8 · TypeScript · Tailwind v4</p>
          </div>
          <div className="rounded-lg border border-border bg-surface p-3.5 space-y-0.5">
            <span className="text-xs text-muted-foreground">Data Source</span>
            <p className="font-mono text-xs text-foreground">FastAPI Management API (/api/v1)</p>
          </div>
          <div className="rounded-lg border border-border bg-surface p-3.5 space-y-0.5">
            <span className="text-xs text-muted-foreground">Backend</span>
            <p className="font-mono text-xs text-foreground">GyuLab Core Engine via Management Worker</p>
          </div>
          <div className="rounded-lg border border-border bg-surface p-3.5 space-y-0.5">
            <span className="text-xs text-muted-foreground">Registration Policy</span>
            <p className="font-mono text-xs text-foreground">Disabled (Admin-only provisioning)</p>
          </div>
        </CardContent>
      </Card>

      {/* Admin-only User & Role Project Assignment Management */}
      <PermissionGuard permission="users:manage">
        <Card className="overflow-hidden">
          <CardHeader className="flex-wrap">
            <div className="flex items-center gap-2">
              <CardTitle className="flex items-center gap-2">
                <Users className="h-4 w-4 text-muted-foreground" />
                User Accounts &amp; Project Access 
              </CardTitle>
              <Badge variant="info">Admin Only</Badge>
            </div>
            <Button size="sm" onClick={() => setAddOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              Add Member
            </Button>
          </CardHeader>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-surface text-xs font-medium text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">User</th>
                  <th className="px-4 py-3">Role / Status</th>
                  <th className="px-4 py-3">Assigned Projects</th>
                  <th className="px-4 py-3">Expiration</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {users.map((u) => {
                  const userProjects = assignments[u.id] ?? []
                  const isAdmin = u.role === 'admin'
                  const expiresLabel = u.expiresAt
                    ? new Date(u.expiresAt).toLocaleDateString('en-CA')
                    : 'Never'
                  return (
                    <tr key={u.id} className="hover:bg-accent/40 align-middle transition-colors">
                      <td className="px-4 py-3 whitespace-nowrap">
                        <p className={cn('font-medium', u.disabled ? 'text-muted-foreground line-through' : 'text-foreground')}>
                          {u.name}
                        </p>
                        <p className="font-mono text-xs text-muted-foreground">{u.email}</p>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant={isAdmin ? 'primary' : 'default'}>
                            {ROLE_LABELS[u.role]}
                          </Badge>
                          {u.disabled && <Badge variant="danger">Disabled</Badge>}
                          {u.mustChangePassword && <Badge variant="warning">PW change req</Badge>}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        {isAdmin ? (
                          <span className="font-mono text-xs text-muted-foreground">All projects (*)</span>
                        ) : (
                          <div className="flex flex-wrap gap-1.5">
                            {projectAccessError && <span className="text-xs text-status-danger">Could not load assignable projects.</span>}
                            {ALL_PROJECTS.map((proj) => {
                              const checked = userProjects.includes(proj)
                              return (
                                <label
                                  key={proj}
                                  className={cn(
                                    'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 font-mono text-xs cursor-pointer transition-colors select-none',
                                    checked
                                      ? 'border-primary/40 bg-primary/10 text-foreground'
                                      : 'border-border bg-surface text-muted-foreground hover:border-border-strong',
                                  )}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={() => toggleProject(u.id, proj)}
                                  />
                                  <span>{proj}</span>
                                </label>
                              )
                            })}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-muted-foreground whitespace-nowrap">
                        {expiresLabel}
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap">
                        {!isAdmin && (
                          <div className="inline-flex items-center justify-end gap-1.5">
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => {
                                void usersApi.setUserDisabled(u.id, !u.disabled).then(refreshUsers).then(() => toast.info('Account status updated')).catch((e: Error) => toast.error(e.message))
                              }}
                            >
                              {u.disabled ? (
                                <>
                                  <UserCheck className="h-3.5 w-3.5" />
                                  Enable
                                </>
                              ) : (
                                <>
                                  <UserX className="h-3.5 w-3.5" />
                                  Disable
                                </>
                              )}
                            </Button>
                            <Button
                              size="sm"
                              variant="destructive"
                              aria-label={`Delete ${u.name}`}
                              onClick={() => setDeleteTarget(u)}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Delete
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>
      </PermissionGuard>

      <AddMemberDialog open={addOpen} onOpenChange={setAddOpen} />

      <ConfirmActionDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(o) => !o && setDeleteTarget(null)}
        title="Delete Member Account"
        targetResource={deleteTarget ? `${deleteTarget.name} (${deleteTarget.email})` : ''}
        impactDescription="Immediately removes this developer account and revokes all assigned project permissions regardless of remaining expiration days."
        confirmLabel="Delete Member"
        onConfirm={() => {
          if (!deleteTarget) return
          void usersApi.deleteUser(deleteTarget.id).then(refreshUsers).then(() => { toast.success('Member removed'); setDeleteTarget(null) }).catch((e: Error) => toast.error(e.message))
        }}
      />
    </div>
  )
}

type ExpiryPreset = '7' | '30' | '90' | '180' | 'custom' | 'never'

const EXPIRY_PRESETS: { id: ExpiryPreset; label: string; days?: number }[] = [
  { id: '7', label: '7 days', days: 7 },
  { id: '30', label: '30 days', days: 30 },
  { id: '90', label: '90 days (3m)', days: 90 },
  { id: '180', label: '180 days (6m)', days: 180 },
  { id: 'never', label: 'No expiry' },
]

function AddMemberDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const setUsers = useAuthStore((s) => s.setUsers)
  const { data: ALL_PROJECTS = [] } = useQuery({ queryKey: ['assignable-projects'], queryFn: usersApi.listAssignableProjects, enabled: open, retry: false })
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [preset, setPreset] = useState<ExpiryPreset>('90')
  const [expiryDate, setExpiryDate] = useState(() => toDateInputValue(90))
  const [expiryTime, setExpiryTime] = useState('23:59')
  const [selectedProjects, setSelectedProjects] = useState<string[]>([])
  const [createdTempPass, setCreatedTempPass] = useState<string | null>(null)
  const [createdEmail, setCreatedEmail] = useState<string>('')

  const minDate = toDateInputValue(1)

  const toggle = (proj: string) => {
    setSelectedProjects((prev) =>
      prev.includes(proj) ? prev.filter((p) => p !== proj) : [...prev, proj],
    )
  }

  const handleSelectPreset = (next: ExpiryPreset, days?: number) => {
    setPreset(next)
    if (days) {
      setExpiryDate(toDateInputValue(days))
    }
  }

  const handleClose = (nextOpen: boolean) => {
    if (!nextOpen) {
      setCreatedTempPass(null)
      setName('')
      setEmail('')
      setPreset('90')
      setExpiryDate(toDateInputValue(90))
      setExpiryTime('23:59')
      setSelectedProjects([])
    }
    onOpenChange(nextOpen)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || !email.trim()) return
    const expiresAt = preset === 'never' || !expiryDate ? undefined : new Date(`${expiryDate}T${expiryTime || '23:59'}:00`).toISOString()
    try {
      const result = await usersApi.createUser({ name: name.trim(), email: email.trim(), assignedProjects: selectedProjects, expiresAt })
      setCreatedEmail(result.user.email); setCreatedTempPass(result.temporaryPassword); setUsers(await usersApi.listUsers())
      toast.success('Temporary developer account created')
    } catch (error) { toast.error(error instanceof Error ? error.message : 'Account creation failed') }
  }

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>Add Temporary Member </DialogTitle>
            <Badge variant="default">Developer</Badge>
          </div>
          <DialogDescription>
            Provision an individual Developer account with a specific expiration schedule and one-time temporary password.
          </DialogDescription>
        </DialogHeader>

        {createdTempPass ? (
          <div className="space-y-4 text-sm">
            <div className="rounded-lg border border-status-healthy/40 bg-status-healthy/10 p-4 space-y-2.5">
              <p className="font-medium text-foreground">Developer account created </p>
              <p className="font-mono text-xs text-muted-foreground">{createdEmail}</p>
              <div className="flex items-center justify-between gap-2 rounded-lg border border-border bg-background px-3 py-2">
                <span className="font-mono text-sm text-foreground">{createdTempPass}</span>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Copy temporary password"
                  onClick={() => {
                    void navigator.clipboard?.writeText(createdTempPass)
                    toast.success('Copied temporary password')
                  }}
                >
                  <Copy className="h-4 w-4" />
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                The user must change this temporary password on first login.
              </p>
            </div>
            <DialogFooter>
              <Button onClick={() => handleClose(false)}>Done</Button>
            </DialogFooter>
          </div>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 text-sm">
            {/* Row 1: Name & Email aligned in clean 2-col grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
              <div className="space-y-1.5">
                <label htmlFor="member-name" className="block text-xs font-medium text-muted-foreground">
                  Name
                </label>
                <Input
                  id="member-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Teammate name"
                  required
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="member-email" className="block text-xs font-medium text-muted-foreground">
                  Email
                </label>
                <Input
                  id="member-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder={`dev2@${siteConfig.internalDomain}`}
                  className="font-mono"
                  required
                />
              </div>
            </div>

            {/* Row 2: Concrete Expiration Date & Time */}
            <div className="rounded-lg border border-border bg-surface p-3.5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                  <Calendar className="h-3.5 w-3.5 text-primary" />
                  Account Expiration
                </span>
                <span className="font-mono text-xs text-muted-foreground">
                  {preset === 'never' ? 'No automatic expiration' : `${expiryDate} ${expiryTime}`}
                </span>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {EXPIRY_PRESETS.map((item) => {
                  const active = preset === item.id
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => handleSelectPreset(item.id, item.days)}
                      className={cn(
                        'rounded-md border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                        active
                          ? 'border-primary bg-primary/15 text-primary'
                          : 'border-border bg-background text-muted-foreground hover:border-border-strong hover:text-foreground',
                      )}
                    >
                      {item.label}
                    </button>
                  )
                })}
              </div>

              {preset !== 'never' && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-0.5">
                  <div className="space-y-1">
                    <label htmlFor="member-expiry-date" className="block text-xs text-muted-foreground">
                      End date
                    </label>
                    <Input
                      id="member-expiry-date"
                      type="date"
                      min={minDate}
                      value={expiryDate}
                      onChange={(e) => {
                        setExpiryDate(e.target.value)
                        setPreset('custom')
                      }}
                      className="font-mono"
                      required
                    />
                  </div>
                  <div className="space-y-1">
                    <label htmlFor="member-expiry-time" className="block text-xs text-muted-foreground">
                      End time
                    </label>
                    <Input
                      id="member-expiry-time"
                      type="time"
                      value={expiryTime}
                      onChange={(e) => {
                        setExpiryTime(e.target.value)
                        setPreset('custom')
                      }}
                      className="font-mono"
                      required
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Row 3: Uniform aligned grid of Assigned Projects */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="block text-xs font-medium text-muted-foreground">Assigned projects</span>
                <span className="font-mono text-xs text-muted-foreground">
                  {selectedProjects.length} selected
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {ALL_PROJECTS.map((proj) => {
                  const checked = selectedProjects.includes(proj)
                  return (
                    <label
                      key={proj}
                      className={cn(
                        'flex items-center gap-2 rounded-lg border px-3 py-2 font-mono text-xs cursor-pointer transition-colors select-none',
                        checked
                          ? 'border-primary/50 bg-primary/10 text-foreground'
                          : 'border-border bg-surface text-muted-foreground hover:border-border-strong',
                      )}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggle(proj)}
                        className="shrink-0"
                      />
                      <span className="truncate">{proj}</span>
                    </label>
                  )
                })}
              </div>
            </div>

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => handleClose(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={!name.trim() || !email.trim()}>
                Create Member
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
