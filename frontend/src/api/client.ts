import type {
  CreateProjectInput,
  LogEntry,
  OverviewData,
  Project,
  ProjectStage,
  ProjectStatus,
  UpdateVisibilityInput,
} from '@/types/domain'

/**
 * Proposed FastAPI management API contract.
 * Currently fulfilled by MSW handlers in mock mode.
 * Replace VITE_API_BASE_URL when connecting to a real FastAPI backend.
 */
import { request as request } from '@/api/http'

export const gyulabApi = {
  getOverview: () => request<OverviewData>('/overview'),

  listProjects: () => request<Project[]>('/projects'),

  getProject: (idOrName: string) => request<Project>(`/projects/${encodeURIComponent(idOrName)}`),

  createProject: (input: CreateProjectInput) =>
    request<Project>('/projects', {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  performProjectAction: (
    id: string,
    action: 'start' | 'stop' | 'restart' | 'redeploy' | 'backup' | 'rollback',
    confirmName?: string,
  ) =>
    request<{ project: Project; message: string; status: ProjectStatus }>(`/projects/${encodeURIComponent(id)}/actions`, {
      method: 'POST',
      body: JSON.stringify({ action, confirmName }),
    }),

  toggleDatabaseAttachment: (projectId: string, attachmentId: string, attach: boolean) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/databases/${encodeURIComponent(attachmentId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ attach }),
    }),

  updateVisibility: (projectId: string, input: UpdateVisibilityInput) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/visibility`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    }),

  updateProjectStage: (projectId: string, stage: ProjectStage) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}/stage`, {
      method: 'PATCH',
      body: JSON.stringify({ stage }),
    }),

  deleteProject: (id: string, confirmName: string) =>
    request<{ deletedId: string; message: string }>(`/projects/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirmName }),
    }),

  getProjectLogs: (id: string) => request<LogEntry[]>(`/projects/${encodeURIComponent(id)}/logs`),
}
