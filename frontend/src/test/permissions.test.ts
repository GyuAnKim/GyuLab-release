import { describe, expect, it } from 'vitest'
import { canAccessProject, hasPermission } from '@/lib/permissions'
import type { AuthUser } from '@/types/auth'

const admin: AuthUser = {
  id: 'test-admin',
  name: 'Test Admin',
  email: 'admin@example.com',
  role: 'admin',
  assignedProjects: ['*'],
  mfaEnabled: true,
  lastLoginAt: '2026-12-20T00:00:00Z',
}

const developer: AuthUser = {
  id: 'test-dev',
  name: 'Test Dev',
  email: 'dev@example.com',
  role: 'developer',
  assignedProjects: ['myproject', 'demo', 'autoproject'],
  mfaEnabled: false,
  lastLoginAt: '2026-12-20T00:00:00Z',
}

describe('RBAC permissions (2-role model)', () => {
  it('grants full management and destructive permissions to admin only', () => {
    expect(hasPermission(admin, 'projects:delete')).toBe(true)
    expect(hasPermission(admin, 'databases:credentials:view')).toBe(true)
    expect(hasPermission(admin, 'users:manage')).toBe(true)
    expect(hasPermission(admin, 'audit:view')).toBe(true)
  })

  it('restricts developer to read-only assigned projects without global logs, credentials, or mutations', () => {
    expect(hasPermission(developer, 'projects:view')).toBe(true)
    expect(hasPermission(developer, 'deployments:view')).toBe(true)
    expect(hasPermission(developer, 'logs:view')).toBe(false)
    expect(hasPermission(developer, 'projects:create')).toBe(false)
    expect(hasPermission(developer, 'projects:manage')).toBe(false)
    expect(hasPermission(developer, 'projects:delete')).toBe(false)
    expect(hasPermission(developer, 'databases:credentials:view')).toBe(false)
    expect(hasPermission(developer, 'audit:view')).toBe(false)

    expect(canAccessProject(developer, 'myproject')).toBe(true)
    expect(canAccessProject(developer, 'delete-test')).toBe(false)
  })

  it('denies everything when unauthenticated', () => {
    expect(hasPermission(null, 'overview:view')).toBe(false)
    expect(canAccessProject(null, 'demo')).toBe(false)
  })
})
