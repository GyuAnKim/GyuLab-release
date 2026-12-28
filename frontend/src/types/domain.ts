export type ProjectStatus = 'running' | 'stopped' | 'degraded' | 'deploying' | 'error'
export type ProjectStage = 'production' | 'test'
export type Visibility = 'private' | 'public'
export type ExposureProvider = 'cloudflare-tunnel' | 'tailscale-funnel'
export type ShareDuration = '1h' | '24h' | '7d' | '30d' | 'always'
export type ShareAccessMode = 'public' | 'invite_only'

export interface PublicExposureConfig {
  provider: ExposureProvider
  accessMode?: ShareAccessMode
  publicUrl: string
  expiresIn: ShareDuration
  enabledAt: string
  expiresAt?: string | null
  activeInvites?: number
  activeSessions?: number
}

export type PublicShareProviders = Record<
  ExposureProvider,
  {
    available: boolean
    domain: string
    configuredDomain?: string
    binaryInstalled?: boolean
    serviceActive?: boolean
    reason: string
  }
>

export interface UpdateVisibilityInput {
  visibility: Visibility
  provider?: ExposureProvider
  accessMode?: ShareAccessMode
  publicUrl?: string
  expiresIn?: ShareDuration
}

export interface ShareInviteItem {
  id: string
  projectId: string
  projectName: string
  label: string
  tokenHint: string
  pinProtected: boolean
  maxUses: number | null
  useCount: number
  activeSessions: number
  status: 'active' | 'expired' | 'revoked' | 'exhausted'
  createdBy: string
  createdAt: string | null
  expiresAt: string | null
  revokedAt: string | null
  revokedBy: string | null
  lastUsedAt: string | null
  shareActive: boolean
}

export interface CreateShareInviteInput {
  label: string
  expiresIn: ShareDuration
  maxUses?: number | null
  pin?: string
}

export interface CertificateMetadata {
  subject: string
  issuer: string
  validFrom: string | null
  expiresAt: string | null
  daysRemaining: number | null
  fingerprintSha256: string
}

export interface PublicShareOverview {
  internalPki: {
    domainSuffix: string
    crlEndpoint: string
    leafCertificate: CertificateMetadata | null
    rootCa: CertificateMetadata | null
  }
  tailscaleFunnel: {
    available: boolean
    domain: string
    httpsEnabled: boolean
    certificate: CertificateMetadata | null
    ports: {
      publicPort: number
      gatewayPort: number
      funnelActive: boolean
      projectName: string | null
      accessMode: ShareAccessMode | null
      publicUrl: string
    }[]
  }
  cloudflareTunnel: {
    available: boolean
    configuredDomain: string
    wildcardPattern: string
    gatewayEndpoint: string
    binaryInstalled: boolean
    serviceActive: boolean
    reason: string
  }
  activeShares: (PublicExposureConfig & {
    projectId: string
    projectName: string
  })[]
}
export type DatabaseEngine = 'postgres' | 'mysql' | 'mongodb'
export type DatabaseStatus = 'active' | 'detached' | 'failed' | 'deleted' | 'recovering'
export type DeploymentStatus = 'succeeded' | 'failed' | 'building' | 'rolled_back'
export type ServiceHealth = 'healthy' | 'degraded' | 'down' | 'maintenance'
export type TimeRange = '1h' | '6h' | '24h' | '7d'

export interface EnvVariable {
  key: string
  maskedValue: string
  source: 'injected' | 'user' | 'system'
  engine?: DatabaseEngine
}

export interface ProjectDatabaseAttachment {
  id: string
  databaseId: string
  engine: DatabaseEngine
  version: string
  databaseName: string
  host: string
  port: number
  networkName: string
  attached: boolean
  status: DatabaseStatus
  connectionHealth: ServiceHealth
  envPrefix: 'GYULAB_POSTGRES_' | 'GYULAB_MYSQL_' | 'GYULAB_MONGODB_'
  lastVerifiedAt: string
  activeSessions: number
  sizeMb: number
  lastBackupAt: string | null
  backupVerified: boolean
}

export type ProjectFramework =
  | 'FastAPI'
  | 'Static Site'
  | 'Static + API'
  | 'Node.js'
  | 'Next.js'
  | 'Worker'
  | 'PHP'
  | 'Custom Docker'
  | 'React + Vite'

export interface Project {
  id: string
  name: string
  displayName: string
  description: string
  stage?: ProjectStage
  status: ProjectStatus
  framework: ProjectFramework
  runtime: string
  domain: string
  visibility: Visibility
  publicExposure?: PublicExposureConfig | null
  internalPort: number
  hostPort: number | null
  containerName: string
  imageTag: string
  canRollback?: boolean
  networkName: string
  httpsEnabled: boolean
  certExpiresAt: string
  cpuPercent: number
  memoryMb: number
  memoryLimitMb: number
  uptimeSeconds: number
  lastDeployedAt: string
  createdAt: string
  gitBranch: string
  gitCommit: string
  repoUrl?: string
  databases: ProjectDatabaseAttachment[]
  envVars: EnvVariable[]
  lastBackupAt: string | null
  backupVerified: boolean
  tags: string[]
}

export type DeploymentTrigger = 'manual' | 'auto' | 'rollback' | 'system'

export interface Deployment {
  id: string
  projectId: string
  projectName: string
  profileId?: string
  profileName?: string
  targetType?: string
  targetName?: string
  artifactSha256?: string
  restoredFromVersion?: string
  version: string
  commitSha: string
  fullCommitSha?: string
  commitMessage: string
  branch: string
  trigger?: DeploymentTrigger
  phase?: string
  status: DeploymentStatus
  triggeredBy: string
  startedAt: string
  finishedAt: string | null
  durationSeconds: number
  imageDigest: string
  isCurrent?: boolean
  canRollback: boolean
  rollbackBackupId?: string
  logs: string[]
  errorSummary?: string | null
}

export type GitAuthMode = 'public' | 'ssh'
export type GitConnectionStatus = 'connected' | 'disconnected' | 'error' | 'untested'

export interface GitBranchItem {
  name: string
  commitSha: string
  shortSha: string
  isDefault?: boolean
  isSelected?: boolean
}

export interface GitCommitItem {
  sha: string
  shortSha: string
  message: string
  author: string
  committedAt: string
  isDeployed?: boolean
}

export interface GitRollbackTarget {
  backupId: string
  deploymentId: string
  version: string
  commitSha: string
  fullCommitSha: string
  commitMessage: string
  branch: string
  imageDigest: string
  createdAt: string
}

export interface MigrationPlan {
  project: string
  commitSha: string
  branch: string
  planId: string
  pending: { id: string; engine: string; database: string; commands: unknown[] }[]
  backupTargets: { engine: string; database: string; connection: string }[]
}

export interface ProjectGitOverview {
  migrationRecoveryRequired?: boolean
  projectId: string
  projectName: string
  connected: boolean
  repoUrl: string
  repoFullName: string
  authMode: GitAuthMode
  branch: string
  appPath: string
  connectionStatus: GitConnectionStatus
  lastCheckedAt: string | null
  lastCheckError: string | null
  hasDeployKey: boolean
  deployPublicKey: string | null
  deployKeyFingerprint: string | null
  autoDeploy: boolean
  hasWebhookSecret: boolean
  webhookSecretMasked: string
  webhookUrl: string
  tailscaleIp: string
  workflowYaml: string
  rootCaCert: string
  currentVersion: string
  deployedCommit: {
    sha: string
    shortSha: string
    message: string
    branch: string
    deployedAt: string | null
  } | null
  latestCommit: {
    sha: string
    shortSha: string
    message: string
    author: string
    committedAt: string | null
    branch: string
  } | null
  updateAvailable: boolean
  compareUrl: string | null
  activeDeployment: Deployment | null
  rollbackTargets: GitRollbackTarget[]
}

export interface BackupRecord {
  id: string
  targetType: 'project' | 'database'
  targetId: string
  targetName: string
  projectName: string
  engine?: DatabaseEngine
  sizeBytes: number
  createdAt: string
  checksumSha256: string
  verified: boolean
  verificationStatus: 'verified' | 'pending' | 'failed'
  restoreOutcome?: 'completed' | 'compensated' | 'failed'
  retentionDays: number
}

export interface ActivityEvent {
  id: string
  action: string
  targetType: 'project' | 'database' | 'deployment' | 'backup' | 'network' | 'security' | 'server'
  targetName: string
  actor: string
  result: 'success' | 'warning' | 'error'
  timestamp: string
  details: string
}

export interface SystemAlert {
  id: string
  severity: 'critical' | 'warning' | 'info'
  title: string
  message: string
  source: string
  timestamp: string
  acknowledged: boolean
}

export interface InfrastructureService {
  id: string
  name: string
  category: 'proxy' | 'dns' | 'network' | 'runtime' | 'security' | 'database' | 'time'
  status: ServiceHealth
  version: string
  uptime: string
  detail: string
  endpoint?: string
}

export interface MetricPoint {
  time: string
  cpu: number
  memory: number
  disk: number
  netInMbps: number
  netOutMbps: number
}

export interface ServerSummary {
  id: string
  hostname: string
  os: string
  kernel: string
  architecture: string
  tailscaleIp: string
  lanIp: string
  status: ServiceHealth
  cpuCores: number
  cpuModel: string
  cpuPercent: number
  memoryUsedGb: number
  memoryTotalGb: number
  diskUsedGb: number
  diskTotalGb: number
  uptimeSeconds: number
  dockerVersion: string
  runningContainers: number
  totalContainers: number
  phase9ChecksPassed: number
  phase9ChecksTotal: number
  crlExpiresInDays: number
  loadAverage: [number, number, number]
  cpuTemperature?: number | null
  power?: string
  batteryPercent?: number | null
  volumes?: { name: string; mount: string; usage: string | null; policy: string }[]
}

export interface OverviewData {
  server: ServerSummary | null
  totalProjects: number
  runningProjects: number
  activeDatabases: number
  detachedDatabases: number
  runningContainers: number
  recentDeployments: Deployment[]
  recentBackups: BackupRecord[]
  recentActivity: ActivityEvent[]
  alerts: SystemAlert[]
  infraServices: InfrastructureService[]
  metrics: Record<TimeRange, MetricPoint[]>
}

export interface CreateProjectInput {
  name: string
  description: string
  framework: Project['framework']
  visibility: Visibility
  stage?: ProjectStage
  internalPort: number
  databaseEngine: DatabaseEngine | 'none'
  databaseEngines?: DatabaseEngine[]
  gitBranch: string
  repoUrl?: string
}

export interface LogEntry {
  id: string
  timestamp: string
  level: 'INFO' | 'WARN' | 'ERROR' | 'DEBUG'
  service: string
  message: string
}

export interface ApiMeta {
  simulated: boolean
  source: string
  generatedAt: string
}

export interface ApiResponse<T> {
  data: T
  meta: ApiMeta
}

export type ShowcaseCategory = 'Web App' | 'AI / ML' | 'Tools' | 'Game' | 'Experiment' | 'Other'
export type ShowcaseAccentColor = 'blue' | 'emerald' | 'violet' | 'amber' | 'rose' | 'cyan' | 'indigo' | 'slate'

export interface ProjectShowcaseConfig {
  projectId: string
  projectName: string
  configured: boolean
  enabled: boolean
  eligible: boolean
  eligibilityReason: string
  liveUrl: string
  publicationSource: '' | 'gyulab' | 'external'
  shareAccessMode: 'private' | 'invite_only' | 'public'
  showcaseHost: string
  showcaseUrl: string
  displayTitle: string
  tagline: string
  description: string
  category: ShowcaseCategory
  tags: string[]
  showRepo: boolean
  repoUrl: string
  detectedRepoUrl: string
  showDocs: boolean
  docsLabel: string
  docsUrl: string
  externalUrl: string
  featured: boolean
  accentColor: ShowcaseAccentColor
  hasThumbnail: boolean
  thumbnailVersion: string
  adminThumbnailUrl: string
  publicThumbnailUrl: string
  visits: number
  likes: number
  updatedBy: string
  updatedAt: string | null
  categories: ShowcaseCategory[]
  accentColors: ShowcaseAccentColor[]
}

export interface ShowcaseSiteSettings {
  host: string
  url: string
  title: string
  heroHeadline: string
  subtitle: string
  homeLabel: string
  homeUrl: string
  updatedBy: string
  updatedAt: string | null
}

export interface UpdateShowcaseSiteSettingsInput {
  title?: string
  heroHeadline?: string
  subtitle?: string
  homeLabel?: string
  homeUrl?: string
}

export interface UpdateProjectShowcaseInput {
  enabled?: boolean
  displayTitle?: string
  tagline?: string
  description?: string
  category?: ShowcaseCategory
  tags?: string[]
  showRepo?: boolean
  repoUrl?: string
  showDocs?: boolean
  docsLabel?: string
  docsUrl?: string
  externalUrl?: string
  featured?: boolean
  accentColor?: ShowcaseAccentColor
}
