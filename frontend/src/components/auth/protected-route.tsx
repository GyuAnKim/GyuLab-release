import { Navigate, useLocation } from 'react-router-dom'
import { hasPermission } from '@/lib/permissions'
import { useAuthStore } from '@/stores/auth-store'
import type { Permission } from '@/types/auth'

export function ProtectedRoute({
  requiredPermission,
  children,
}: {
  requiredPermission?: Permission
  children: React.ReactNode
}) {
  const session = useAuthStore((s) => s.session)
  const location = useLocation()

  if (!session) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  }

  if (requiredPermission && !hasPermission(session.user, requiredPermission)) {
    return (
      <Navigate
        to="/403"
        replace
        state={{ from: location.pathname, requiredPermission }}
      />
    )
  }

  return <>{children}</>
}
