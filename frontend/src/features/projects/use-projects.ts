import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { gyulabApi } from '@/api/client'
import type { CreateProjectInput, ProjectStage, UpdateVisibilityInput } from '@/types/domain'

export function useProjectsQuery() {
  return useQuery({
    queryKey: ['projects'],
    queryFn: gyulabApi.listProjects,
  })
}

export function useProjectQuery(idOrName: string | undefined) {
  return useQuery({
    queryKey: ['projects', idOrName],
    queryFn: () => gyulabApi.getProject(idOrName ?? ''),
    enabled: Boolean(idOrName),
  })
}

export function useProjectLogsQuery(id: string | undefined) {
  return useQuery({
    queryKey: ['projects', id, 'logs'],
    queryFn: () => gyulabApi.getProjectLogs(id ?? ''),
    enabled: Boolean(id),
  })
}

export function useCreateProjectMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: CreateProjectInput) => gyulabApi.createProject(input),
    onSuccess: (project) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['assignable-projects'] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      toast.success(`Project "${project.name}" provisioned`)
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}

export function useProjectActionMutation(projectId: string, projectName?: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (action: 'start' | 'stop' | 'restart' | 'redeploy' | 'backup' | 'rollback') =>
      gyulabApi.performProjectAction(projectId, action, action === 'rollback' ? projectName : undefined),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['projects', res.project.name] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      void qc.invalidateQueries({ queryKey: ['backups'] })
      void qc.invalidateQueries({ queryKey: ['deployments'] })
      toast.success(res.message)
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}

export function useToggleDatabaseAttachmentMutation(projectId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ attachmentId, attach }: { attachmentId: string; attach: boolean }) =>
      gyulabApi.toggleDatabaseAttachment(projectId, attachmentId, attach),
    onSuccess: (project, vars) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['projects', project.name] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      toast.success(`Database ${vars.attach ? 'attached' : 'detached'} on isolated bridge`)
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}

export function useUpdateVisibilityMutation(projectId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: UpdateVisibilityInput) => gyulabApi.updateVisibility(projectId, input),
    onSuccess: (project) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['projects', project.name] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      toast.success(
        project.visibility === 'public'
          ? `Public sharing enabled for ${project.name}`
          : `${project.name} restricted to Tailscale private access`,
      )
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}

export function useUpdateProjectStageMutation(projectId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (stage: ProjectStage) => gyulabApi.updateProjectStage(projectId, stage),
    onSuccess: (project) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['projects', project.name] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      toast.success(
        project.stage === 'test'
          ? `${project.name} tagged as Test`
          : `${project.name} tagged as Production`,
      )
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}

export function useDeleteProjectMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, confirmName }: { id: string; confirmName: string }) =>
      gyulabApi.deleteProject(id, confirmName),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['projects'] })
      void qc.invalidateQueries({ queryKey: ['assignable-projects'] })
      void qc.invalidateQueries({ queryKey: ['overview'] })
      void qc.invalidateQueries({ queryKey: ['backups'] })
      void qc.invalidateQueries({ queryKey: ['deployments'] })
      toast.success(res.message)
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })
}
