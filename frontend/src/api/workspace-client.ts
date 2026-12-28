import { request } from '@/api/http'
import type {
  Workspace,
  WorkspaceArchive,
  WorkspaceCommandResult,
  WorkspaceGrantInput,
  WorkspaceLimits,
} from '@/types/workspace'

function path(project: string) {
  return `/projects/${encodeURIComponent(project)}/workspace`
}

function action<T>(project: string, name: string, input: object = {}) {
  return request<T>(`${path(project)}/${name}`, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export const workspaceApi = {
  configureDatabase: (project: string, engine: string) => action<Workspace>(project, "db_configure", { engine }),
  enableDatabase: (project: string, engine: string, enabled: boolean) => action<Workspace>(project, "db_enable", { engine, enabled }),
  deleteDatabase: (project: string, engine: string, confirmation: string, password: string) => action<{ archiveId: string }>(project, "db_delete", {engine, confirmation, password}),
  restoreDatabase: (project: string, engine: string, archiveId: string, confirmation: string, password: string) => action<Workspace>(project, "db_restore", {engine, archiveId, confirmation, password}),
  openDatabaseConsole: (project: string, engine: string) => action<{ready: boolean}>(project, "db_console_open", {engine}),
  databaseConsoleTicket: (project: string, engine: string) => action<{url: string}>(project, "db_console_ticket", {engine}),
  databaseCredentials: (project: string, engine: string) => action<{username: string; password: string; host: string; port: number; database: string}>(project, "db_credentials", {engine}),
  queryDatabase: (project: string, input: object) => action<WorkspaceCommandResult>(project, "db_query", input),
  get: (project: string) => request<Workspace>(path(project)),
  create: (project: string, limits: WorkspaceLimits) => action<Workspace>(project, 'create', limits),
  start: (project: string) => action<Workspace>(project, 'start'),
  stop: (project: string) => action<Workspace>(project, 'stop'),
  setLimits: (project: string, limits: Omit<WorkspaceLimits, 'diskMiB'>) => action<Workspace>(project, 'limits', limits),
  setPackages: (project: string, packages: string[]) => action<Workspace>(project, 'packages', { packages }),
  grant: (project: string, input: WorkspaceGrantInput) => action<Workspace>(project, 'grant', input),
  revoke: (project: string, grantId: string, password: string) => action<Workspace>(project, 'revoke', { grantId, password }),
  execute: (project: string, argv: string[]) => action<WorkspaceCommandResult>(project, 'execute', { argv }),
  delete: (project: string, confirmation: string, password: string) =>
    action<{ archiveId: string }>(project, 'delete', { confirmation, password }),
  restore: (project: string, archiveId: string, confirmation: string, password: string) =>
    action<Workspace>(project, 'restore', { archiveId, confirmation, password }),
  promote: (project: string, commitSha: string, confirmation: string, password: string) =>
    action<{ message?: string }>(project, 'promote', { commitSha, confirmation, password }),
  archives: (projectName: string, offset: number) => {
    const params = new URLSearchParams({
      kind: 'recycleWorkspace',
      project: projectName,
      sort: 'createdAt',
      order: 'desc',
      offset: String(offset),
      limit: '20',
    })
    return request<{ items: WorkspaceArchive[]; total: number; offset: number; limit: number }>(`/retention/backups?${params}`)
  },
}
