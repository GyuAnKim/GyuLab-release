import type { DatabaseEngine, ExposureProvider, ShareAccessMode, ShareDuration } from '@/types/domain'

export type DeploymentTarget = 'gyulab_private' | 'gyulab_public' | 'personal_cloud' | 'school_server'
export type ProfileEnvironment = 'development' | 'staging' | 'production' | 'demo'
export type ProfileAccessMode = 'private' | 'invite_only' | 'public'
export type ProfileDbMode = 'none' | 'isolated' | 'external'
export type ProfileRuntime = 'docker' | 'static' | 'process'
export type ProfileStatus = 'not_deployed' | 'running' | 'stopped' | 'deploying' | 'failed'
export type ProfileAction = 'start' | 'stop' | 'restart' | 'redeploy'

export interface ProfileRuntimeProject {
  id: string
  name: string
  slug: string
}

export interface ProfileDatabase {
  mode: ProfileDbMode
  engines: DatabaseEngine[]
  host: string
  port: number | null
  name: string
}

export interface ProfileEnvVar {
  key: string
  secret: boolean
  /** null for secret variables: values are write-only. */
  value: string | null
  updatedAt: string | null
}

export interface DeploymentProfile {
  id: string
  projectId: string
  projectName: string
  name: string
  description: string
  isDefault: boolean
  requiresApproval: boolean
  runtimeProject: ProfileRuntimeProject | null
  provisionable: boolean
  publicUrl: string | null
  publicProvider: ExposureProvider | null
  /** Fields mirrored from the project's live configuration (read-only in the UI). */
  managedFields: string[]
  targetType: DeploymentTarget
  targetRef: string
  environment: ProfileEnvironment
  repoUrl: string
  branch: string
  appPath: string
  runtime: ProfileRuntime
  deployDir: string
  database: ProfileDatabase
  domain: string
  accessMode: ProfileAccessMode
  status: ProfileStatus
  currentVersion: string
  deployedCommit: string
  deployedAt: string | null
  createdBy: string
  createdAt: string
  updatedAt: string
  envVars: ProfileEnvVar[]
}

export interface ProfileOptions {
  targets: DeploymentTarget[]
  environments: ProfileEnvironment[]
  accessModes: ProfileAccessMode[]
  databaseModes: ProfileDbMode[]
  databaseEngines: DatabaseEngine[]
  runtimesByTarget: Record<DeploymentTarget, ProfileRuntime[]>
  accessByTarget: Record<DeploymentTarget, ProfileAccessMode[]>
  maxProfiles: number
  maxEnvVars: number
}

export interface ProjectProfiles {
  projectId: string
  projectName: string
  profiles: DeploymentProfile[]
  options: ProfileOptions
}

export interface ProfileInput {
  name?: string
  description?: string
  targetType?: DeploymentTarget
  targetRef?: string
  environment?: ProfileEnvironment
  repoUrl?: string
  branch?: string
  appPath?: string
  runtime?: ProfileRuntime
  deployDir?: string
  database?: ProfileDatabase
  domain?: string
  accessMode?: ProfileAccessMode
  requiresApproval?: boolean
}

export interface ProfileProvisionInput {
  slug?: string
  provider?: ExposureProvider
  expiresIn?: ShareDuration
  accessMode?: ShareAccessMode
}

export interface ProfileActionInput {
  action: ProfileAction
  confirmName?: string
  password?: string
}

export interface ProfileVisibilityInput {
  visibility: 'private' | 'public'
  provider?: ExposureProvider
  expiresIn?: ShareDuration
  accessMode?: ShareAccessMode
}

export type ExternalServerType = 'personal_cloud' | 'school_server'
export type ExternalProtocol = 'ssh' | 'sftp'
export type ExternalAuthMode = 'key' | 'password'
export type ExternalHttpsMode = 'none' | 'caddy' | 'nginx_certbot' | 'reverse_proxy'

export interface ExternalServerSettings {
  domain?: string
  httpsMode?: ExternalHttpsMode
  appPort?: number
  dockerNetwork?: string
  runMode?: 'static' | 'process'
  startCommand?: string
}

export interface ExternalServer {
  id: string
  name: string
  serverType: ExternalServerType
  host: string
  port: number
  username: string
  protocol: ExternalProtocol
  authMode: ExternalAuthMode
  hasPrivateKey: boolean
  hasPassword: boolean
  hostKeyVerified: boolean
  hostKeyFingerprint: string
  baseDir: string
  capabilities: Record<string, unknown>
  settings: ExternalServerSettings
  connectionStatus: 'connected' | 'error' | 'untested'
  lastCheckedAt: string | null
  lastCheckError: string | null
  createdBy: string
  createdAt: string
  updatedAt: string
}

export interface ExternalServerInput {
  name?: string
  serverType?: ExternalServerType
  host?: string
  port?: number
  username?: string
  protocol?: ExternalProtocol
  authMode?: ExternalAuthMode
  privateKey?: string
  password?: string
  knownHostsLine?: string
  baseDir?: string
  settings?: ExternalServerSettings
}

export interface ExternalRelease {
  id: string
  deploymentId: string
  projectId: string
  projectName: string
  profileId: string
  profileName: string
  serverId: string
  serverName: string
  serverType: ExternalServerType
  version: string
  commitSha: string
  fullCommitSha: string
  branch: string
  archiveSha256: string
  remoteReleasePath: string
  remoteBackupPath: string
  status: string
  createdBy: string
  createdAt: string
}

export interface ProjectExportRecord {
  id: string
  projectId: string
  projectName: string
  sha256: string
  sizeBytes: number
  includeDbBackup: boolean
  manifest: {
    schemaVersion?: string
    framework?: string
    fileCount?: number
    profileCount?: number
    excludedSecrets?: string[]
    includedDatabases?: { engine: string; backupId: string; file: string; originalDatabaseName?: string }[]
  }
  createdBy: string
  createdAt: string
  available: boolean
}

export interface ProjectExportInspect {
  id: string
  sha256: string
  verified: boolean
  manifest: ProjectExportRecord['manifest']
  profiles: { name: string; targetType: DeploymentTarget; environment: ProfileEnvironment; isDefault?: boolean }[]
  envTemplate: Record<string, { key: string; secret: boolean; value: string }[]>
}

export interface RemoteDbConnection {
  id: string
  projectId: string
  projectName: string
  name: string
  engine: DatabaseEngine
  location: 'remote' | 'local'
  host: string
  port: number
  databaseName: string
  username: string
  hasPassword: boolean
  tlsMode: 'disable' | 'prefer' | 'require'
  canBackup: boolean
  canRestore: boolean
  autoRecoverySupported: boolean
  connectionStatus: 'connected' | 'error' | 'untested'
  lastCheckedAt: string | null
  lastCheckError: string | null
  createdBy: string
  createdAt: string
}

export interface RemoteMigrationPlan {
  planId: string
  connection: RemoteDbConnection
  appliedCount: number
  pendingCount: number
  pending: { id: string; engine: DatabaseEngine; checksum: string; compiled: unknown[] }[]
  autoRecoverySupported: boolean
}

export interface RemoteMigrationHistoryItem {
  id: string
  connectionId: string
  connectionName: string
  engine: DatabaseEngine
  planId: string
  appliedIds: string[]
  backupSha256: string
  autoRecoveryEnabled: boolean
  recovered: boolean
  status: string
  logs: string[]
  errorSummary: string | null
  actor: string
  startedAt: string
  finishedAt: string | null
}
