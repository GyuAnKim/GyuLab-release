import type { AuthUser, Permission, UserRole } from '@/types/auth'

export const ROLE_LABELS: Record<UserRole, string> = {
  admin: 'Administrator',
  developer: 'Developer',
}

export const ROLE_DESCRIPTIONS: Record<UserRole, string> = {
  admin: 'Full infrastructure management, destructive operations, security, audit logs, and user management.',
  developer: 'Read-only access to assigned projects, deployment history, and permitted logs. May execute commands in explicitly granted development sandboxes.',
}

/**
 * Centralized UI permission matrix (2-role model: Admin & Developer).
 * NOTE: Frontend checks are strictly for usability and NEVER a security boundary.
 * The future FastAPI backend must independently enforce authentication, authorization,
 * resource ownership, and audit logging.
 */
export const ROLE_PERMISSIONS: Record<UserRole, readonly Permission[]> = {
  admin: [
    'overview:view',
    'projects:view',
    'projects:create',
    'projects:manage',
    'projects:delete',
    'deployments:view',
    'deployments:manage',
    'databases:view',
    'databases:manage',
    'databases:credentials:view',
    'backups:view',
    'backups:manage',
    'servers:view',
    'containers:view',
    'networking:view',
    'domains:view',
    'storage:view',
    'monitoring:view',
    'logs:view',
    'notifications:view',
    'security:view',
    'security:manage',
    'audit:view',
    'settings:view',
    'settings:manage',
    'users:manage',
  ],
  developer: [
    'overview:view',
    'projects:view',
    'deployments:view',
    'notifications:view',
  ],
}

export function hasPermission(user: AuthUser | null, permission: Permission): boolean {
  if (!user) return false
  return ROLE_PERMISSIONS[user.role].includes(permission)
}

export function canAccessProject(user: AuthUser | null, projectName: string): boolean {
  if (!user) return false
  if (user.role === 'admin' || user.assignedProjects.includes('*')) return true
  return user.assignedProjects.includes(projectName)
}
