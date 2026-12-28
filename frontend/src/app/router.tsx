import { lazy, Suspense } from 'react'
import { createBrowserRouter, Navigate } from 'react-router-dom'
import { ProtectedRoute } from '@/components/auth/protected-route'
import { AppShell } from '@/components/layout/app-shell'
import { Skeleton } from '@/components/ui/feedback'

const LoginPage = lazy(() =>
  import('@/features/auth/login-page').then((m) => ({ default: m.LoginPage })),
)
const UnauthorizedPage = lazy(() =>
  import('@/features/auth/unauthorized-page').then((m) => ({ default: m.UnauthorizedPage })),
)
const OverviewPage = lazy(() =>
  import('@/features/overview/overview-page').then((m) => ({ default: m.OverviewPage })),
)
const ProjectsPage = lazy(() =>
  import('@/features/projects/projects-page').then((m) => ({ default: m.ProjectsPage })),
)
const ProjectDetailPage = lazy(() =>
  import('@/features/projects/project-detail-page').then((m) => ({ default: m.ProjectDetailPage })),
)
const DatabasesPage = lazy(() =>
  import('@/features/databases/databases-page').then((m) => ({ default: m.DatabasesPage })),
)
const DeploymentsPage = lazy(() =>
  import('@/features/deployments/deployments-page').then((m) => ({ default: m.DeploymentsPage })),
)
const BackupsPage = lazy(() =>
  import('@/features/backups/backups-page').then((m) => ({ default: m.BackupsPage })),
)
const ServersPage = lazy(() =>
  import('@/features/servers/servers-page').then((m) => ({ default: m.ServersPage })),
)
const ContainersPage = lazy(() =>
  import('@/features/containers/containers-page').then((m) => ({ default: m.ContainersPage })),
)
const NetworkingPage = lazy(() =>
  import('@/features/networking/networking-page').then((m) => ({ default: m.NetworkingPage })),
)
const DomainsPage = lazy(() =>
  import('@/features/domains/domains-page').then((m) => ({ default: m.DomainsPage })),
)
const MonitoringPage = lazy(() =>
  import('@/features/monitoring/monitoring-page').then((m) => ({ default: m.MonitoringPage })),
)
const LogsPage = lazy(() =>
  import('@/features/logs/logs-page').then((m) => ({ default: m.LogsPage })),
)
const NotificationsPage = lazy(() =>
  import('@/features/notifications/notifications-page').then((m) => ({ default: m.NotificationsPage })),
)
const SecurityPage = lazy(() =>
  import('@/features/security/security-page').then((m) => ({ default: m.SecurityPage })),
)
const SystemAdminPage = lazy(() =>
  import('@/features/system-admin/system-admin-page').then((m) => ({ default: m.SystemAdminPage })),
)
const AuditLogsPage = lazy(() =>
  import('@/features/audit-logs/audit-logs-page').then((m) => ({ default: m.AuditLogsPage })),
)
const SettingsPage = lazy(() =>
  import('@/features/settings/settings-page').then((m) => ({ default: m.SettingsPage })),
)

function RouteFallback() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-8 w-52" />
      <Skeleton className="h-64 w-full" />
    </div>
  )
}

function withSuspense(node: React.ReactNode) {
  return <Suspense fallback={<RouteFallback />}>{node}</Suspense>
}

export const router = createBrowserRouter([
  { path: '/login', element: withSuspense(<LoginPage />) },
  {
    path: '/',
    element: (
      <ProtectedRoute>
        <AppShell />
      </ProtectedRoute>
    ),
    children: [
      { index: true, element: <ProtectedRoute requiredPermission="overview:view">{withSuspense(<OverviewPage />)}</ProtectedRoute> },
      { path: '403', element: withSuspense(<UnauthorizedPage />) },
      { path: 'projects', element: <ProtectedRoute requiredPermission="projects:view">{withSuspense(<ProjectsPage />)}</ProtectedRoute> },
      { path: 'projects/:projectName', element: <ProtectedRoute requiredPermission="projects:view">{withSuspense(<ProjectDetailPage />)}</ProtectedRoute> },

      // Stage 3
      {
        path: 'deployments',
        element: <ProtectedRoute requiredPermission="deployments:view">{withSuspense(<DeploymentsPage />)}</ProtectedRoute>,
      },
      {
        path: 'databases',
        element: <ProtectedRoute requiredPermission="databases:view">{withSuspense(<DatabasesPage />)}</ProtectedRoute>,
      },
      {
        path: 'backups',
        element: <ProtectedRoute requiredPermission="backups:view">{withSuspense(<BackupsPage />)}</ProtectedRoute>,
      },
      {
        path: 'servers',
        element: <ProtectedRoute requiredPermission="servers:view">{withSuspense(<ServersPage />)}</ProtectedRoute>,
      },
      {
        path: 'containers',
        element: <ProtectedRoute requiredPermission="containers:view">{withSuspense(<ContainersPage />)}</ProtectedRoute>,
      },

      // Stage 4
      {
        path: 'networking',
        element: <ProtectedRoute requiredPermission="networking:view">{withSuspense(<NetworkingPage />)}</ProtectedRoute>,
      },
      {
        path: 'domains',
        element: <ProtectedRoute requiredPermission="domains:view">{withSuspense(<DomainsPage />)}</ProtectedRoute>,
      },
      {
        path: 'storage',
        element: <Navigate to="/servers#storage" replace />,
      },
      {
        path: 'monitoring',
        element: <ProtectedRoute requiredPermission="monitoring:view">{withSuspense(<MonitoringPage />)}</ProtectedRoute>,
      },
      {
        path: 'logs',
        element: <ProtectedRoute requiredPermission="logs:view">{withSuspense(<LogsPage />)}</ProtectedRoute>,
      },

      // Stage 5
      {
        path: 'notifications',
        element: <ProtectedRoute requiredPermission="notifications:view">{withSuspense(<NotificationsPage />)}</ProtectedRoute>,
      },
      {
        path: 'security',
        element: <ProtectedRoute requiredPermission="security:view">{withSuspense(<SecurityPage />)}</ProtectedRoute>,
      },
      {
        path: 'system',
        element: <ProtectedRoute requiredPermission="servers:view">{withSuspense(<SystemAdminPage />)}</ProtectedRoute>,
      },
      {
        path: 'audit-logs',
        element: <ProtectedRoute requiredPermission="audit:view">{withSuspense(<AuditLogsPage />)}</ProtectedRoute>,
      },
      {
        path: 'settings',
        element: <ProtectedRoute requiredPermission="settings:view">{withSuspense(<SettingsPage />)}</ProtectedRoute>,
      },

      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
])
