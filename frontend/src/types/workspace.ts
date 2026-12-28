export interface WorkspaceLimits {
  cpu: number
  memoryMiB: number
  diskMiB: number
  pids: number
}

export interface WorkspaceGrant {
  id: string
  kind: 'human' | 'ai'
  user_id: string | null
  label: string
  expires: number
  revoked: boolean
  active: boolean
}

export type DevelopmentEngine = "postgres" | "mysql" | "mongodb"
export interface DevelopmentDatabaseArchive {
  archiveId: string
  engine: DevelopmentEngine
  created: number
  sizeBytes: number
}
export interface DevelopmentDatabase {
  engine: DevelopmentEngine | null
  state: string
  enabled?: boolean
  host?: string
  port?: number
  database?: string
  credentialsFile?: string
}

export type Workspace = { enabled: false } | ({
  enabled: true
  projectId: string
  state: string
  packages: string[]
  sshUser: string
  sshPort: number
  sshHost: string
  hostPublicKey: string | null
  grants?: WorkspaceGrant[]
  linuxUser?: string
  allowedPackages?: string[]
  developmentDatabase?: DevelopmentDatabase
  developmentDatabases?: DevelopmentDatabase[]
  availableDevelopmentEngines?: DevelopmentEngine[]
  developmentDatabaseArchives?: DevelopmentDatabaseArchive[]
} & WorkspaceLimits)

export interface WorkspaceArchive {
  id: string
  projectName: string
  targetId: string
  createdAt: string
  sizeBytes: number
  expiresAt: string | null
  pinned: boolean
  state: string
}

export interface WorkspaceCommandResult {
  exitCode: number
  output: string
  truncated: boolean
}

export interface WorkspaceGrantInput {
  kind: 'human' | 'ai'
  userId?: string
  label: string
  publicKey: string
  hours: number
  password: string
}
