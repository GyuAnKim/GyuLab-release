import type {
  BackupRecord,
  CertificateMetadata,
  CreateShareInviteInput,
  Deployment,
  GitAuthMode,
  GitBranchItem,
  GitCommitItem,
  ProjectGitOverview,
  ProjectShowcaseConfig,
  MigrationPlan,
  PublicExposureConfig,
  PublicShareOverview,
  ServerSummary,
  ShareInviteItem,
  ShowcaseSiteSettings,
  UpdateProjectShowcaseInput,
  UpdateShowcaseSiteSettingsInput,
} from '@/types/domain'
import type {
  ContainerInfo,
  CreateDatabaseInput,
  ManagedDatabase,
  RecoveryRecord,
  SystemPackageListResponse,
  SystemPackagePlan,
  SystemServiceListResponse,
} from '@/types/resources'

import type {
  DeploymentProfile,
  ExternalRelease,
  ExternalServer,
  ExternalServerInput,
  ProfileActionInput,
  ProfileInput,
  ProfileProvisionInput,
  ProfileVisibilityInput,
  ProjectExportInspect,
  ProjectExportRecord,
  ProjectProfiles,
  RemoteDbConnection,
  RemoteMigrationHistoryItem,
  RemoteMigrationPlan,
} from '@/types/profiles'

import { API_BASE, request as req, uploadBinary } from '@/api/http'

export const resourcesApi = {
  // Databases
  listDatabases: () => req<ManagedDatabase[]>('/databases'),
  createDatabase: (input: CreateDatabaseInput) =>
    req<ManagedDatabase>('/databases', { method: 'POST', body: JSON.stringify(input) }),
  setDatabaseAttached: (id: string, attach: boolean) =>
    req<ManagedDatabase>(`/databases/${encodeURIComponent(id)}/attachment`, {
      method: 'PATCH',
      body: JSON.stringify({ attach }),
    }),
  testDatabaseConnection: (id: string) =>
    req<{ ok: boolean; latencyMs: number; message: string }>(`/databases/${encodeURIComponent(id)}/test`, {
      method: 'POST',
    }),
  resetDatabasePassword: (id: string) =>
    req<{ database: ManagedDatabase; message: string }>(`/databases/${encodeURIComponent(id)}/reset-password`, {
      method: 'POST',
    }),
  backupDatabase: (id: string) =>
    req<BackupRecord>(`/databases/${encodeURIComponent(id)}/backup`, { method: 'POST' }),
  deleteDatabase: (id: string, confirmPhrase: string) =>
    req<ManagedDatabase>(`/databases/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirmPhrase }),
    }),
  recoverDatabase: (id: string, confirmPhrase: string) =>
    req<ManagedDatabase>(`/databases/${encodeURIComponent(id)}/recover`, { method: 'POST', body: JSON.stringify({ confirmPhrase }) }),

  revealCredentials: (id: string, password: string) =>
    req<{ username: string; password: string; url: string }>(`/databases/${encodeURIComponent(id)}/credentials/reveal`, { method: 'POST', body: JSON.stringify({ password }) }),
  restoreDatabase: (id: string, backupId: string, confirmPhrase: string) =>
    req<ManagedDatabase>(`/databases/${encodeURIComponent(id)}/restore`, { method: 'POST', body: JSON.stringify({ backupId, confirmPhrase }) }),

  // Deployments & Phase 13 Git Integration + Phase 4 Unified History
  listDeployments: (projectName?: string, target?: string, profileId?: string) => {
    const qs = new URLSearchParams()
    if (projectName) qs.set('project', projectName)
    if (target) qs.set('target', target)
    if (profileId) qs.set('profileId', profileId)
    const query = qs.toString()
    return req<Deployment[]>(`/deployments${query ? `?${query}` : ''}`)
  },
  rollbackDeployment: (id: string, confirmName: string) =>
    req<{ message: string; version?: string }>(`/deployments/${encodeURIComponent(id)}/rollback`, {
      method: 'POST',
      body: JSON.stringify({ confirmName }),
    }),
  getProjectGit: (projectIdOrName: string) =>
    req<ProjectGitOverview>(`/projects/${encodeURIComponent(projectIdOrName)}/git`),
  saveProjectGit: (
    projectIdOrName: string,
    input: { repoUrl: string; authMode: GitAuthMode; branch?: string; appPath?: string; verify?: boolean },
  ) =>
    req<ProjectGitOverview>(`/projects/${encodeURIComponent(projectIdOrName)}/git`, {
      method: 'PUT',
      body: JSON.stringify(input),
    }),
  disconnectProjectGit: (projectIdOrName: string) =>
    req<ProjectGitOverview>(`/projects/${encodeURIComponent(projectIdOrName)}/git`, {
      method: 'DELETE',
    }),
  testProjectGit: (
    projectIdOrName: string,
    input?: { repoUrl?: string; authMode?: GitAuthMode; branch?: string },
  ) =>
    req<{ ok: boolean; repoUrl: string; defaultBranch: string; branches: GitBranchItem[]; git: ProjectGitOverview }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/test`,
      {
        method: 'POST',
        body: JSON.stringify(input ?? {}),
      },
    ),
  generateDeployKey: (projectIdOrName: string) =>
    req<ProjectGitOverview>(`/projects/${encodeURIComponent(projectIdOrName)}/git/deploy-key`, {
      method: 'POST',
      body: JSON.stringify({}),
    }),
  deleteDeployKey: (projectIdOrName: string) =>
    req<ProjectGitOverview>(`/projects/${encodeURIComponent(projectIdOrName)}/git/deploy-key`, {
      method: 'DELETE',
    }),
  listGitBranches: (projectIdOrName: string) =>
    req<{ defaultBranch: string; currentBranch: string; branches: GitBranchItem[] }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/branches`,
    ),
  listGitCommits: (projectIdOrName: string, branch?: string, limit = 15) =>
    req<{ branch: string; commits: GitCommitItem[] }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/commits?limit=${limit}${
        branch ? `&branch=${encodeURIComponent(branch)}` : ''
      }`,
    ),
  previewProjectMigrations: (projectIdOrName: string, input: { branch?: string; commitSha?: string }) =>
    req<MigrationPlan>(`/projects/${encodeURIComponent(projectIdOrName)}/git/migrations/preview`, { method: "POST", body: JSON.stringify(input) }),
  recoverProjectMigration: (projectIdOrName: string, input: { confirmName: string; password: string }) =>
    req<{ message: string }>(`/projects/${encodeURIComponent(projectIdOrName)}/git/migrations/recover`, { method: "POST", body: JSON.stringify(input) }),
  deployProjectGit: (projectIdOrName: string, input?: { branch?: string; commitSha?: string; migrationPlanId?: string; confirmName?: string; password?: string }) =>
    req<{
      deploymentId: string
      version: string
      commitSha: string
      branch: string
      imageDigest: string
      rollbackBackupId: string
      message: string
    }>(`/projects/${encodeURIComponent(projectIdOrName)}/git/deploy`, {
      method: 'POST',
      body: JSON.stringify(input ?? {}),
    }),
  setProjectAutoDeploy: (projectIdOrName: string, enabled: boolean) =>
    req<{ git: ProjectGitOverview; webhookSecret?: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/auto-deploy`,
      {
        method: 'PATCH',
        body: JSON.stringify({ enabled }),
      },
    ),
  rotateWebhookSecret: (projectIdOrName: string) =>
    req<{ webhookSecret: string; git: ProjectGitOverview }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/webhook-secret`,
      {
        method: 'POST',
        body: JSON.stringify({}),
      },
    ),
  rollbackProjectVersion: (projectIdOrName: string, backupId: string, confirmName: string) =>
    req<{ message: string; version?: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/git/rollback`,
      {
        method: 'POST',
        body: JSON.stringify({ backupId, confirmName }),
      },
    ),

  // Deployment Profiles (Phase 1)
  listProjectProfiles: (projectIdOrName: string) =>
    req<ProjectProfiles>(`/projects/${encodeURIComponent(projectIdOrName)}/profiles`),
  createProjectProfile: (projectIdOrName: string, input: ProfileInput) =>
    req<DeploymentProfile>(`/projects/${encodeURIComponent(projectIdOrName)}/profiles`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  updateProjectProfile: (projectIdOrName: string, profileId: string, input: ProfileInput) =>
    req<DeploymentProfile>(`/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    }),
  deleteProjectProfile: (projectIdOrName: string, profileId: string, confirmName: string) =>
    req<{ deletedId: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}`,
      { method: 'DELETE', body: JSON.stringify({ confirmName }) },
    ),
  setProfileEnvVar: (projectIdOrName: string, profileId: string, key: string, value: string, secret: boolean) =>
    req<DeploymentProfile>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/env/${encodeURIComponent(key)}`,
      { method: 'PUT', body: JSON.stringify({ value, secret }) },
    ),
  deleteProfileEnvVar: (projectIdOrName: string, profileId: string, key: string) =>
    req<DeploymentProfile>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/env/${encodeURIComponent(key)}`,
      { method: 'DELETE' },
    ),
  provisionProjectProfile: (projectIdOrName: string, profileId: string, input: ProfileProvisionInput = {}) =>
    req<{ profileId: string; environmentProject: { id: string; name: string; slug: string; domain: string }; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/provision`,
      { method: 'POST', body: JSON.stringify(input) },
    ),
  performProfileAction: (projectIdOrName: string, profileId: string, input: ProfileActionInput) =>
    req<{ profileId: string; projectName: string; status: string; message: string; rollbackBackupId?: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/actions`,
      { method: 'POST', body: JSON.stringify(input) },
    ),
  updateProfileVisibility: (projectIdOrName: string, profileId: string, input: ProfileVisibilityInput) =>
    req<{ profileId: string; projectName: string; visibility: 'private' | 'public'; targetType: string; accessMode: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/visibility`,
      { method: 'PATCH', body: JSON.stringify(input) },
    ),

  // External Deployment Engine (Phase 3)
  listExternalServers: () => req<ExternalServer[]>('/external-servers'),
  scanExternalHostKey: (host: string, port = 22) =>
    req<{ host: string; port: number; knownHostsLine: string; fingerprint: string }>('/external-servers/scan-host-key', {
      method: 'POST',
      body: JSON.stringify({ host, port }),
    }),
  createExternalServer: (input: ExternalServerInput) =>
    req<ExternalServer>('/external-servers', { method: 'POST', body: JSON.stringify(input) }),
  updateExternalServer: (serverId: string, input: ExternalServerInput) =>
    req<ExternalServer>(`/external-servers/${encodeURIComponent(serverId)}`, { method: 'PATCH', body: JSON.stringify(input) }),
  deleteExternalServer: (serverId: string, confirmName: string) =>
    req<{ deletedId: string; message: string }>(`/external-servers/${encodeURIComponent(serverId)}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirmName }),
    }),
  testExternalServer: (serverId: string) =>
    req<{ ok: boolean; server: ExternalServer }>(`/external-servers/${encodeURIComponent(serverId)}/test`, {
      method: 'POST',
      body: JSON.stringify({}),
    }),
  deployExternalProfile: (projectIdOrName: string, profileId: string, input: { confirmName?: string; password?: string; commitSha?: string } = {}) =>
    req<{ deploymentId: string; releaseId: string; version: string; serverName: string; archiveSha256: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/external/deploy`,
      { method: 'POST', body: JSON.stringify(input) },
    ),
  performExternalAction: (projectIdOrName: string, profileId: string, action: 'start' | 'stop' | 'restart') =>
    req<{ profileId: string; serverName: string; status: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/external/actions`,
      { method: 'POST', body: JSON.stringify({ action }) },
    ),
  getExternalStatus: (projectIdOrName: string, profileId: string, tail = 100) =>
    req<{ status: string; serverName: string; logs: string[] }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/external/status?tail=${tail}`,
    ),
  listExternalReleases: (projectIdOrName: string, profileId: string) =>
    req<ExternalRelease[]>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/external/releases`,
    ),
  rollbackExternalProfile: (projectIdOrName: string, profileId: string, input: { releaseId: string; confirmName: string; password: string }) =>
    req<{ deploymentId: string; version: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/profiles/${encodeURIComponent(profileId)}/external/rollback`,
      { method: 'POST', body: JSON.stringify(input) },
    ),

  // Project Export / Import (Phase 5)
  listProjectExports: (projectName?: string) =>
    req<ProjectExportRecord[]>(projectName ? `/exports?project=${encodeURIComponent(projectName)}` : '/exports'),
  inspectProjectExport: (exportId: string) =>
    req<ProjectExportInspect>(`/exports/${encodeURIComponent(exportId)}`),
  exportDownloadUrl: (exportId: string) =>
    `${API_BASE}/exports/${encodeURIComponent(exportId)}/download`,
  uploadProjectExport: (file: File) =>
    uploadBinary<ProjectExportRecord & { message: string }>('/exports/upload', file),
  exportProject: (projectIdOrName: string, includeDbBackup: boolean) =>
    req<{ id: string; projectName: string; sha256: string; sizeBytes: number; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/export`,
      { method: 'POST', body: JSON.stringify({ includeDbBackup }) },
    ),
  importProjectExport: (
    exportId: string,
    input: {
      targetProjectName: string
      databaseEngines?: string[]
      restoreDbBackup?: boolean
      envVars?: Record<string, { value: string; secret: boolean; profileName?: string }>
      createProfiles?: boolean
    },
  ) =>
    req<{
      projectName: string
      projectId: string
      restoredProfiles: string[]
      restoredDatabases: string[]
      restoredDatabaseBackups: string[]
      message: string
    }>(
      `/exports/${encodeURIComponent(exportId)}/import`,
      { method: 'POST', body: JSON.stringify(input) },
    ),

  // Remote Database Migrations (Phase 6)
  listRemoteDbConnections: (projectIdOrName: string) =>
    req<RemoteDbConnection[]>(`/projects/${encodeURIComponent(projectIdOrName)}/remote-databases`),
  createRemoteDbConnection: (
    projectIdOrName: string,
    input: {
      name?: string
      engine?: 'postgres' | 'mysql' | 'mongodb'
      location: 'remote' | 'local'
      managedDatabaseId?: string
      host?: string
      port?: number
      databaseName?: string
      username?: string
      password?: string
      tlsMode?: 'disable' | 'prefer' | 'require'
    },
  ) =>
    req<RemoteDbConnection>(`/projects/${encodeURIComponent(projectIdOrName)}/remote-databases`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  deleteRemoteDbConnection: (projectIdOrName: string, connId: string, confirmName: string) =>
    req<{ deletedId: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/remote-databases/${encodeURIComponent(connId)}`,
      { method: 'DELETE', body: JSON.stringify({ confirmName }) },
    ),
  testRemoteDbConnection: (projectIdOrName: string, connId: string) =>
    req<{ ok: boolean; connection: RemoteDbConnection }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/remote-databases/${encodeURIComponent(connId)}/test`,
      { method: 'POST', body: JSON.stringify({}) },
    ),
  previewRemoteDbMigration: (projectIdOrName: string, connId: string) =>
    req<RemoteMigrationPlan>(
      `/projects/${encodeURIComponent(projectIdOrName)}/remote-databases/${encodeURIComponent(connId)}/migrations/preview`,
      { method: 'POST', body: JSON.stringify({}) },
    ),
  executeRemoteDbMigration: (
    projectIdOrName: string,
    connId: string,
    input: { planId: string; confirmName: string; password: string; allowWithoutAutoRecovery?: boolean },
  ) =>
    req<{ historyId: string; applied: string[]; backupSha256: string; status: string; message: string }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/remote-databases/${encodeURIComponent(connId)}/migrations/execute`,
      { method: 'POST', body: JSON.stringify(input) },
    ),
  listRemoteDbHistory: (projectIdOrName: string) =>
    req<RemoteMigrationHistoryItem[]>(`/projects/${encodeURIComponent(projectIdOrName)}/remote-databases/history`),

  // Backups & Recovery
  listBackups: () => req<BackupRecord[]>('/backups'),
  verifyBackup: (id: string) =>
    req<BackupRecord>(`/backups/${encodeURIComponent(id)}/verify`, { method: 'POST' }),
  listRecoveryHistory: () => req<RecoveryRecord[]>('/backups/recovery-history'),
  simulateRestore: (backupId: string) =>
    req<RecoveryRecord>(`/backups/${encodeURIComponent(backupId)}/restore`, { method: 'POST' }),
  deleteBackups: (input: {
    ids: string[]
    password: string
    confirmation: string
    permanentConfirmation: string
    earlyConfirmation?: string
    pinnedConfirmation?: string
  }) =>
    req<{ items: Array<{ id: string; result: string; estimatedBytes?: number }>; failed: number }>(
      '/retention/backups/delete',
      {
        method: 'POST',
        body: JSON.stringify(input),
      },
    ),

  // Servers & Containers
  listServers: () => req<ServerSummary[]>('/servers'),
  listContainers: () => req<ContainerInfo[]>('/containers'),

  // Phase 12 — Public Access, Domains, TLS & Invite Sharing
  getPublicShareOverview: () => req<PublicShareOverview>('/public-share/overview'),
  updateCloudflareDomain: (domain: string, password: string) =>
    req<PublicShareOverview['cloudflareTunnel']>('/public-share/cloudflare', {
      method: 'PUT',
      body: JSON.stringify({ domain, password }),
    }),
  provisionTailscaleCert: () =>
    req<{ domain: string; certificate: CertificateMetadata }>('/public-share/tailscale/cert', {
      method: 'POST',
      body: JSON.stringify({}),
    }),
  listProjectInvites: (projectIdOrName: string) =>
    req<{ exposure: PublicExposureConfig | null; invites: ShareInviteItem[] }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites`,
    ),
  createProjectInvite: (projectIdOrName: string, input: CreateShareInviteInput) =>
    req<{ invite: ShareInviteItem; inviteUrl: string; token: string; pinRequired: boolean }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites`,
      {
        method: 'POST',
        body: JSON.stringify(input),
      },
    ),
  revokeProjectInvite: (projectIdOrName: string, inviteId: string) =>
    req<{ invite: ShareInviteItem; revokedSessions: number }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites/${encodeURIComponent(inviteId)}/revoke`,
      {
        method: 'POST',
        body: JSON.stringify({}),
      },
    ),
  revokeAllProjectInvites: (projectIdOrName: string) =>
    req<{ revokedInvites: number; revokedSessions: number }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites/revoke-all`,
      {
        method: 'POST',
        body: JSON.stringify({}),
      },
    ),
  deleteProjectInvite: (projectIdOrName: string, inviteId: string) =>
    req<{ deletedId: string; label: string; deletedSessions: number }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites/${encodeURIComponent(inviteId)}`,
      { method: 'DELETE' },
    ),
  clearInactiveProjectInvites: (projectIdOrName: string) =>
    req<{ deletedInvites: number }>(
      `/projects/${encodeURIComponent(projectIdOrName)}/invites`,
      { method: 'DELETE' },
    ),

  // Public Showcase
  getProjectShowcase: (projectIdOrName: string) =>
    req<ProjectShowcaseConfig>(`/projects/${encodeURIComponent(projectIdOrName)}/showcase`),
  updateProjectShowcase: (projectIdOrName: string, input: UpdateProjectShowcaseInput) =>
    req<ProjectShowcaseConfig>(`/projects/${encodeURIComponent(projectIdOrName)}/showcase`, {
      method: 'PUT',
      body: JSON.stringify(input),
    }),
  uploadProjectShowcaseThumbnail: (projectIdOrName: string, file: Blob) =>
    uploadBinary<ProjectShowcaseConfig>(
      `/projects/${encodeURIComponent(projectIdOrName)}/showcase/thumbnail`,
      file,
      file.type || 'image/png',
    ),
  deleteProjectShowcaseThumbnail: (projectIdOrName: string) =>
    req<ProjectShowcaseConfig>(`/projects/${encodeURIComponent(projectIdOrName)}/showcase/thumbnail`, {
      method: 'DELETE',
    }),
  getShowcaseSiteSettings: () => req<ShowcaseSiteSettings>('/showcase/settings'),
  updateShowcaseSiteSettings: (input: UpdateShowcaseSiteSettingsInput) =>
    req<ShowcaseSiteSettings>('/showcase/settings', {
      method: 'PUT',
      body: JSON.stringify(input),
    }),

  // Phase 14 — System Packages & Services
  listSystemPackages: (params?: { q?: string; scope?: string; offset?: number; limit?: number }) => {
    const qs = new URLSearchParams()
    if (params?.q) qs.set('q', params.q)
    if (params?.scope) qs.set('scope', params.scope)
    if (params?.offset !== undefined) qs.set('offset', String(params.offset))
    if (params?.limit !== undefined) qs.set('limit', String(params.limit))
    const query = qs.toString()
    return req<SystemPackageListResponse>(`/system/packages${query ? `?${query}` : ''}`)
  },
  planSystemPackage: (action: 'install' | 'remove' | 'upgrade', pkg: string) =>
    req<SystemPackagePlan>('/system/packages/plan', {
      method: 'POST',
      body: JSON.stringify({ action, package: pkg }),
    }),
  applySystemPackage: (input: { planId: string; confirmation: string; password: string }) =>
    req<{ action: string; package: string; message: string; outputTail: string }>('/system/packages/apply', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  listSystemServices: () => req<SystemServiceListResponse>('/system/services'),
  performSystemServiceAction: (unit: string, action: 'start' | 'stop' | 'restart', password: string) =>
    req<{ unit: string; action: string; activeState: string; subState: string; message: string }>(
      `/system/services/${encodeURIComponent(unit)}/action`,
      {
        method: 'POST',
        body: JSON.stringify({ action, password }),
      },
    ),
}
