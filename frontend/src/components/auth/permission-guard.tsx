import { canAccessProject, hasPermission } from '@/lib/permissions'
import { useAuthStore } from '@/stores/auth-store'
import type { Permission, UserRole } from '@/types/auth'

export function useCurrentUser() {
  return useAuthStore((s) => s.session?.user ?? null)
}

export function usePermission(permission: Permission): boolean {
  const user = useCurrentUser()
  return hasPermission(user, permission)
}

export function useProjectAccess(projectName: string | undefined): boolean {
  const user = useCurrentUser()
  if (!projectName) return false
  return canAccessProject(user, projectName)
}

export function PermissionGuard({
  permission,
  fallback = null,
  children,
}: {
  permission: Permission
  fallback?: React.ReactNode
  children: React.ReactNode
}) {
  const allowed = usePermission(permission)
  return allowed ? <>{children}</> : <>{fallback}</>
}

export function RoleGate({
  roles,
  fallback = null,
  children,
}: {
  roles: UserRole[]
  fallback?: React.ReactNode
  children: React.ReactNode
}) {
  const user = useCurrentUser()
  if (!user || !roles.includes(user.role)) return <>{fallback}</>
  return <>{children}</>
}
