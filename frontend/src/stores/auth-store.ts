import { create } from 'zustand'
import type { AuthSession, AuthUser } from '@/types/auth'

interface AuthState {
  session: AuthSession | null
  sessionExpired: boolean
  isInitialized: boolean
  users: AuthUser[]
  projectAssignments: Record<string, string[]>
  setSession: (session: AuthSession) => void
  clearSession: (expired?: boolean) => void
  markExpired: () => void
  setUsers: (users: AuthUser[]) => void
  toggleUserProjectAccess: (userId: string, projectName: string) => void
  addUser: (user: AuthUser) => void
  toggleUserDisabled: (userId: string) => void
  removeUser: (userId: string) => void
}

export const useAuthStore = create<AuthState>((set) => ({
  // Kept strictly in memory (no localStorage token persistence)
  session: null,
  sessionExpired: false,
  isInitialized: false,
  users: [],
  projectAssignments: {},
  setSession: (session) =>
    set({
      session,
      sessionExpired: false,
      isInitialized: true,
    }),
  clearSession: (expired = false) => set({ session: null, sessionExpired: expired, isInitialized: true, users: [], projectAssignments: {} }),
  markExpired: () => set({ session: null, sessionExpired: true, isInitialized: true, users: [], projectAssignments: {} }),
  setUsers: (users) =>
    set({
      users,
      projectAssignments: Object.fromEntries(users.map((u) => [u.id, [...u.assignedProjects]])),
    }),
  toggleUserProjectAccess: (userId, projectName) =>
    set((state) => {
      const current = state.projectAssignments[userId] ?? []
      if (current.includes('*')) return state
      const nextList = current.includes(projectName)
        ? current.filter((p) => p !== projectName)
        : [...current, projectName]
      const nextAssignments = { ...state.projectAssignments, [userId]: nextList }
      const nextSession =
        state.session && state.session.user.id === userId
          ? {
              ...state.session,
              user: { ...state.session.user, assignedProjects: nextList },
            }
          : state.session
      return { projectAssignments: nextAssignments, session: nextSession }
    }),
  addUser: (user) =>
    set((state) => ({
      users: [...state.users, user],
      projectAssignments: {
        ...state.projectAssignments,
        [user.id]: [...user.assignedProjects],
      },
    })),
  toggleUserDisabled: (userId) =>
    set((state) => ({
      users: state.users.map((u) =>
        u.id === userId && u.role !== 'admin' ? { ...u, disabled: !u.disabled } : u,
      ),
    })),
  removeUser: (userId) =>
    set((state) => {
      const target = state.users.find((u) => u.id === userId)
      if (!target || target.role === 'admin') return state
      const nextAssignments = { ...state.projectAssignments }
      delete nextAssignments[userId]
      const nextSession =
        state.session && state.session.user.id === userId ? null : state.session
      return {
        users: state.users.filter((u) => u.id !== userId),
        projectAssignments: nextAssignments,
        session: nextSession,
      }
    }),
}))
