import type {
  DeploymentProfile,
  DeploymentTarget,
  ProfileAccessMode,
  ProfileDatabase,
  ProfileEnvironment,
  ProfileInput,
  ProfileRuntime,
} from '@/types/profiles'

export const TARGET_LABELS: Record<DeploymentTarget, string> = {
  gyulab_private: 'GyuLab Private',
  gyulab_public: 'GyuLab Public',
  personal_cloud: 'Personal Cloud',
  school_server: 'School Server',
}

export const TARGET_HINTS: Record<DeploymentTarget, string> = {
  gyulab_private: 'Runs on the home server, reachable only over Tailscale.',
  gyulab_public: 'Runs on the home server and is shared publicly or by invite.',
  personal_cloud: 'Deploys Docker workloads to your own SSH server.',
  school_server: 'Uploads files over SFTP; static sites or an allowed runtime.',
}

export const ENVIRONMENT_LABELS: Record<ProfileEnvironment, string> = {
  development: 'Development',
  staging: 'Staging',
  production: 'Production',
  demo: 'Demo',
}

export const ENVIRONMENT_PREFIX: Record<ProfileEnvironment, string> = {
  development: 'dev',
  staging: 'stg',
  production: 'prod',
  demo: 'demo',
}

export function suggestInternalEnvName(projectName: string, environment: ProfileEnvironment, explicitSlug?: string): string {
  const prefix = (explicitSlug?.trim().toLowerCase() || ENVIRONMENT_PREFIX[environment] || 'env')
  const maxProj = Math.max(2, 40 - prefix.length - 1)
  const proj = projectName.slice(0, maxProj).replace(/-+$/, '')
  return `${prefix}-${proj}`
}

export const ACCESS_LABELS: Record<ProfileAccessMode, string> = {
  private: 'Private',
  invite_only: 'Invite-only',
  public: 'Public',
}

export const RUNTIME_LABELS: Record<ProfileRuntime, string> = {
  docker: 'Docker',
  static: 'Static site',
  process: 'Server process',
}

export const EXTERNAL_TARGETS: readonly DeploymentTarget[] = ['personal_cloud', 'school_server']

export const isExternalTarget = (target: DeploymentTarget) => EXTERNAL_TARGETS.includes(target)

export interface ProfileDraft {
  name: string
  description: string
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
  requiresApproval: boolean
}

const NO_DATABASE: ProfileDatabase = { mode: 'none', engines: [], host: '', port: null, name: '' }

const DEFAULT_RUNTIME: Record<DeploymentTarget, ProfileRuntime> = {
  gyulab_private: 'docker',
  gyulab_public: 'docker',
  personal_cloud: 'docker',
  school_server: 'static',
}

const DEFAULT_ACCESS: Record<DeploymentTarget, ProfileAccessMode> = {
  gyulab_private: 'private',
  gyulab_public: 'invite_only',
  personal_cloud: 'public',
  school_server: 'public',
}

export function suggestDeployDir(projectName: string, target: DeploymentTarget): string {
  if (target === 'personal_cloud') return `/opt/gyulab/${projectName}`
  if (target === 'school_server') return `public_html/${projectName}`
  return ''
}

export function emptyDraft(projectName: string, target: DeploymentTarget = 'gyulab_private'): ProfileDraft {
  return {
    name: '',
    description: '',
    targetType: target,
    targetRef: '',
    environment: target === 'gyulab_private' ? 'development' : 'production',
    repoUrl: '',
    branch: 'main',
    appPath: '.',
    runtime: DEFAULT_RUNTIME[target],
    deployDir: suggestDeployDir(projectName, target),
    database: { ...NO_DATABASE },
    domain: '',
    accessMode: DEFAULT_ACCESS[target],
    requiresApproval: target !== 'gyulab_private',
  }
}

export function draftFromProfile(profile: DeploymentProfile): ProfileDraft {
  return {
    name: profile.name,
    description: profile.description,
    targetType: profile.targetType,
    targetRef: profile.targetRef,
    environment: profile.environment,
    repoUrl: profile.repoUrl,
    branch: profile.branch,
    appPath: profile.appPath,
    runtime: profile.runtime,
    deployDir: profile.deployDir,
    database: { ...profile.database, engines: [...profile.database.engines] },
    domain: profile.domain,
    accessMode: profile.accessMode,
    requiresApproval: profile.requiresApproval,
  }
}

/** Switching the target resets the fields whose valid values depend on it. */
export function applyTarget(draft: ProfileDraft, projectName: string, target: DeploymentTarget): ProfileDraft {
  const external = isExternalTarget(target)
  const database: ProfileDatabase =
    target === 'school_server' && draft.database.mode === 'isolated' ? { ...NO_DATABASE } : draft.database
  return {
    ...draft,
    targetType: target,
    runtime: DEFAULT_RUNTIME[target],
    accessMode: DEFAULT_ACCESS[target],
    deployDir: external ? draft.deployDir || suggestDeployDir(projectName, target) : '',
    targetRef: external ? draft.targetRef : '',
    database,
  }
}

export function applyDatabaseMode(draft: ProfileDraft, mode: ProfileDatabase['mode']): ProfileDraft {
  if (mode === 'none') return { ...draft, database: { ...NO_DATABASE } }
  if (mode === 'isolated') return { ...draft, database: { ...NO_DATABASE, mode, engines: draft.database.engines } }
  return {
    ...draft,
    database: { ...NO_DATABASE, mode, engines: draft.database.engines.slice(0, 1), host: draft.database.host, port: draft.database.port, name: draft.database.name },
  }
}

/** Light client-side checks; the API remains the authority. Returns an error message or null. */
export function validateDraft(draft: ProfileDraft, isDefault: boolean): string | null {
  if (!draft.name.trim()) return 'Profile name is required'
  if (isDefault) return null
  if (isExternalTarget(draft.targetType) && !draft.deployDir.trim()) return 'Deploy directory is required for external targets'
  if (draft.database.mode === 'isolated' && draft.database.engines.length === 0) return 'Select at least one database engine'
  if (draft.database.mode === 'external') {
    if (draft.database.engines.length !== 1) return 'Select exactly one database engine'
    if (!draft.database.host.trim() || !draft.database.name.trim()) return 'External database host and name are required'
  }
  return null
}

/** The default profile mirrors live project settings, so only its metadata is ever sent. */
export function toPayload(draft: ProfileDraft, isDefault: boolean): ProfileInput {
  const base = {
    name: draft.name.trim(),
    description: draft.description.trim(),
    environment: draft.environment,
    requiresApproval: draft.requiresApproval,
  }
  if (isDefault) return base
  const database: ProfileDatabase = { ...draft.database, host: draft.database.host.trim(), name: draft.database.name.trim() }
  return {
    ...base,
    targetType: draft.targetType,
    targetRef: draft.targetRef.trim(),
    repoUrl: draft.repoUrl.trim(),
    branch: draft.repoUrl.trim() ? draft.branch.trim() || 'main' : 'main',
    appPath: draft.repoUrl.trim() || isExternalTarget(draft.targetType) ? draft.appPath.trim() || '.' : '.',
    runtime: draft.runtime,
    deployDir: isExternalTarget(draft.targetType) ? draft.deployDir.trim() : '',
    database,
    domain: isExternalTarget(draft.targetType) ? draft.domain.trim().toLowerCase() : '',
    accessMode: draft.accessMode,
  }
}

export function describeDatabase(database: ProfileDatabase): string {
  if (database.mode === 'none') return 'No database'
  if (database.mode === 'isolated') return `Isolated · ${database.engines.join(', ') || '—'}`
  return `External · ${database.engines[0] ?? '—'}${database.host ? ` @ ${database.host}` : ''}`
}
