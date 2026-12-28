import type { AuthSession, AuthUser, LoginCredentials, LoginResponse, MfaSetup, VerifyMfaInput } from '@/types/auth'

import { request as authRequest } from '@/api/http'

export const authApi = {
  getSession: () => authRequest<AuthSession>('/auth/me'),

  login: (credentials: LoginCredentials) =>
    authRequest<LoginResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(credentials),
    }),

  verifyMfa: (input: VerifyMfaInput) =>
    authRequest<AuthSession>('/auth/mfa/verify', {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  setupMfa: (password: string, currentCode: string) =>
    authRequest<{ challengeId: string; mfaSetup: MfaSetup }>('/auth/mfa/setup', {
      method: 'POST', body: JSON.stringify({ password, currentCode }),
    }),

  enableMfa: (input: VerifyMfaInput) =>
    authRequest<AuthSession>('/auth/mfa/enable', { method: 'POST', body: JSON.stringify(input) }),

  disableMfa: (password: string, currentCode: string) =>
    authRequest<AuthSession>('/auth/mfa/disable', {
      method: 'POST', body: JSON.stringify({ password, currentCode }),
    }),

  changePassword: (currentPassword: string, newPassword: string) =>
    authRequest<{ ok: boolean }>('/auth/change-password', { method: 'POST', body: JSON.stringify({ currentPassword, newPassword }) }),

  logout: () =>
    authRequest<{ loggedOut: boolean }>('/auth/logout', {
      method: 'POST',
    }),
}

export const usersApi = {
  listUsers: () => authRequest<AuthUser[]>('/users'),
  listAssignableProjects: () => authRequest<string[]>('/users/assignable-projects'),
  setProjectAccess: (userId: string, projectName: string, assigned: boolean) =>
    authRequest<AuthUser>(`/users/${encodeURIComponent(userId)}/projects/${encodeURIComponent(projectName)}`, {
      method: 'PATCH', body: JSON.stringify({ assigned }),
    }),

  createUser: (input: {
    name: string
    email: string
    assignedProjects: string[]
    expiresAt?: string
  }) =>
    authRequest<{ user: AuthUser; temporaryPassword: string }>('/users', {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  updateProjectAccess: (userId: string, assignedProjects: string[]) =>
    authRequest<AuthUser>(`/users/${encodeURIComponent(userId)}/projects`, {
      method: 'PATCH',
      body: JSON.stringify({ assignedProjects }),
    }),

  setUserDisabled: (userId: string, disabled: boolean) =>
    authRequest<AuthUser>(`/users/${encodeURIComponent(userId)}/status`, {
      method: 'PATCH',
      body: JSON.stringify({ disabled }),
    }),

  deleteUser: (userId: string) =>
    authRequest<{ deletedId: string }>(`/users/${encodeURIComponent(userId)}`, {
      method: 'DELETE',
    }),
}
