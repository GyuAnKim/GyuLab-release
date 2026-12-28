import type { DatabaseEngine, DatabaseStatus, ServiceHealth } from '@/types/domain'

export interface ManagedDatabase {
  id: string
  projectId: string
  projectName: string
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
  maskedUsername: string
  maskedPassword: string
  maskedUrl: string
  activeSessions: number
  sizeMb: number
  lastBackupAt: string | null
  backupVerified: boolean
  lastVerifiedAt: string
  deletedAt?: string
  deletionId?: string
}

export interface CreateDatabaseInput {
  projectName: string
  engine: DatabaseEngine
  databaseName: string
  attachImmediately: boolean
}

export interface ContainerInfo {
  id: string
  name: string
  image: string
  projectName: string | null
  role: 'app' | 'database' | 'proxy' | 'dns' | 'system'
  state: 'running' | 'stopped' | 'degraded'
  health: ServiceHealth
  ports: string[]
  networks: string[]
  cpuPercent: number
  memoryMb: number
  memoryLimitMb: number
  uptime: string
  startedAt: string
  logs: string[]
}

export interface RecoveryRecord {
  id: string
  targetName: string
  engine: DatabaseEngine
  backupId: string
  outcome: 'completed' | 'compensated' | 'failed'
  timestamp: string
  durationSeconds: number
  details: string
}

export interface SystemPackageItem {
  name: string
  installed: boolean
  version: string
  candidateVersion: string | null
  upgradable: boolean
  architecture: string
  summary: string
  allowed: boolean
  protected: boolean
}

export interface SystemPackageListResponse {
  items: SystemPackageItem[]
  total: number
  offset: number
  limit: number
  counts: {
    installed: number
    allowed: number
    upgradable: number
    protected: number
  }
  allowlist: string[]
}

export interface SystemPackagePlan {
  planId: string
  action: 'install' | 'remove' | 'upgrade'
  package: string
  currentVersion: string | null
  dependencies: {
    toInstall: string[]
    toRemove: string[]
    toUpgrade: string[]
    protectedRemovals: string[]
    safe: boolean
    rawPreview: string
  }
  expiresAt: string
  confirmationPhrase: string
}

export interface SystemServiceItem {
  unit: string
  description: string
  loadState: string
  activeState: string
  subState: string
  enabledState: string
  activeSince: string | null
  pid: number | null
  memoryMb: number | null
  allowed: boolean
  protected: boolean
}

export interface SystemServiceListResponse {
  items: SystemServiceItem[]
  counts: {
    total: number
    active: number
    allowed: number
    protected: number
  }
}
