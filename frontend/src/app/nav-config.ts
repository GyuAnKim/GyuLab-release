import {
  Activity,
  Archive,
  Box,
  Compass,
  Database,
  FileSearch,
  FlaskConical,
  FolderGit2,
  Globe,
  LayoutDashboard,
  Network,
  Package,
  Rocket,
  ScrollText,
  Server,
  Settings,
  ShieldCheck,
  Terminal,
  type LucideIcon,
} from 'lucide-react'
import type { Permission } from '@/types/auth'
import { siteConfig } from '@/lib/site-config'

export interface NavItem {
  label: string
  path: string
  icon: LucideIcon
  stageReady: boolean
  requiredPermission: Permission
  badge?: string
}

export interface NavGroup {
  label: string
  items: NavItem[]
}

export const navGroups: NavGroup[] = [
  {
    label: 'Workspace',
    items: [
      { label: 'Overview', path: '/', icon: LayoutDashboard, stageReady: true, requiredPermission: 'overview:view' },
      { label: 'Projects', path: '/projects', icon: FolderGit2, stageReady: true, requiredPermission: 'projects:view' },
      { label: 'Deployments', path: '/deployments', icon: Rocket, stageReady: true, requiredPermission: 'deployments:view' },
      { label: 'Databases', path: '/databases', icon: Database, stageReady: true, requiredPermission: 'databases:view' },
      { label: 'Backups', path: '/backups', icon: Archive, stageReady: true, requiredPermission: 'backups:view' },
    ],
  },
  {
    label: 'Infrastructure',
    items: [
      { label: 'Servers', path: '/servers', icon: Server, stageReady: true, requiredPermission: 'servers:view' },
      { label: 'Containers', path: '/containers', icon: Box, stageReady: true, requiredPermission: 'containers:view' },
      { label: 'Networking', path: '/networking', icon: Network, stageReady: true, requiredPermission: 'networking:view' },
      { label: 'Domains', path: '/domains', icon: Globe, stageReady: true, requiredPermission: 'domains:view' },
    ],
  },
  {
    label: 'Observability',
    items: [
      { label: 'Monitoring', path: '/monitoring', icon: Activity, stageReady: true, requiredPermission: 'monitoring:view' },
      { label: 'Logs', path: '/logs', icon: ScrollText, stageReady: true, requiredPermission: 'logs:view' },
    ],
  },
  {
    label: 'Administration',
    items: [
      { label: 'Security', path: '/security', icon: ShieldCheck, stageReady: true, requiredPermission: 'security:view' },
      { label: 'Packages & Services', path: '/system', icon: Package, stageReady: true, requiredPermission: 'servers:view' },
      { label: 'Audit Logs', path: '/audit-logs', icon: FileSearch, stageReady: true, requiredPermission: 'audit:view' },
      { label: 'Settings', path: '/settings', icon: Settings, stageReady: true, requiredPermission: 'settings:view' },
    ],
  },
]

export const allNavItems = navGroups.flatMap((g) => g.items.map((item) => ({ ...item, group: g.label })))

export interface ExternalShortcut {
  label: string
  host: string
  url: string
  icon: LucideIcon
  hideOnHost?: string
}

export const siteShortcuts: ExternalShortcut[] = [
  ...(siteConfig.showcaseHost ? [{
    label: 'Showcase',
    host: siteConfig.showcaseHost,
    url: `https://${siteConfig.showcaseHost}`,
    icon: FlaskConical,
  }] : []),
  ...(siteConfig.developerHost ? [{
    label: 'Dev Portal',
    host: siteConfig.developerHost,
    url: `https://${siteConfig.developerHost}`,
    icon: Terminal,
    hideOnHost: siteConfig.developerHost,
  }] : []),
  ...(siteConfig.homeUrl && siteConfig.homeLabel ? [{
    label: siteConfig.homeLabel,
    host: new URL(siteConfig.homeUrl).hostname,
    url: siteConfig.homeUrl,
    icon: Compass,
  }] : []),
]
