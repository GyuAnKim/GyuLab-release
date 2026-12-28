export type UserRole = 'admin' | 'developer'

export type Permission =
  | 'overview:view'
  | 'projects:view'
  | 'projects:create'
  | 'projects:manage'
  | 'projects:delete'
  | 'deployments:view'
  | 'deployments:manage'
  | 'databases:view'
  | 'databases:manage'
  | 'databases:credentials:view'
  | 'backups:view'
  | 'backups:manage'
  | 'servers:view'
  | 'containers:view'
  | 'networking:view'
  | 'domains:view'
  | 'storage:view'
  | 'monitoring:view'
  | 'logs:view'
  | 'notifications:view'
  | 'security:view'
  | 'security:manage'
  | 'audit:view'
  | 'settings:view'
  | 'settings:manage'
  | 'users:manage'

export interface AuthUser {
  id: string
  name: string
  email: string
  role: UserRole
  /**
   * Project names explicitly assigned to this user.
   * For `admin`, `['*']` represents unrestricted access in the mock UI.
   * The future FastAPI backend must enforce ownership independently.
   */
  assignedProjects: string[]
  mfaEnabled: boolean
  lastLoginAt: string
  expiresAt?: string
  disabled?: boolean
  mustChangePassword?: boolean
}

export interface AuthSession {
  user: AuthUser
  issuedAt: string
  expiresAt: string
  /** In-memory only during mock mode. Never store real tokens in localStorage. */
  simulatedSessionId: string
  csrfToken?: string
}

export interface LoginCredentials {
  email: string
  password: string
}

export interface LoginResponse {
  requiresMfa: boolean
  challengeId?: string
  mfaSetup?: MfaSetup
  session?: AuthSession
  userPreview?: Pick<AuthUser, 'email' | 'name' | 'role'>
}

export interface MfaSetup {
  secret: string
  qrDataUrl: string
  expiresAt: string
}

export interface VerifyMfaInput {
  challengeId: string
  code: string
}
