import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import {
  ArrowUpRight,
  Bell,
  ChevronRight,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Server,
  Sun,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { authApi } from '@/api/auth-client'
import { resourcesApi } from '@/api/resources-client'
import { allNavItems, navGroups, siteShortcuts } from '@/app/nav-config'
import { CommandPalette } from '@/components/layout/command-palette'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { hasPermission, ROLE_LABELS } from '@/lib/permissions'
import { isDeveloperPortal } from '@/lib/site-config'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/auth-store'
import { useUIStore } from '@/stores/ui-store'

function BrandMark({ collapsed }: { collapsed: boolean }) {
  return (
    <Link to="/" className="flex items-center gap-2.5 px-2 py-1 focus:outline-none">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-primary/40 bg-primary/15 text-primary font-mono text-sm font-semibold">
        G
      </div>
      {!collapsed && (
        <div className="flex flex-col leading-tight min-w-0">
          <span className="text-sm font-semibold tracking-tight text-foreground">GyuLab</span>
          <span className="text-xs font-mono text-muted-foreground truncate">{isDeveloperPortal() ? 'developer-workspace' : 'private-cloud'}</span>
        </div>
      )}
    </Link>
  )
}

function SidebarContent({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean
  onNavigate?: () => void
}) {
  const user = useAuthStore((s) => s.session?.user ?? null)
  const { data: servers, isError: serverUnavailable } = useQuery({
    queryKey: ['servers'],
    queryFn: resourcesApi.listServers,
    enabled: Boolean(user && hasPermission(user, 'servers:view') && !collapsed),
    refetchInterval: 30_000,
  })
  const server = servers?.[0]

  const visibleGroups = useMemo(
    () =>
      navGroups
        .map((group) => ({
          ...group,
          items: group.items.filter((item) => hasPermission(user, item.requiredPermission)),
        }))
        .filter((group) => group.items.length > 0),
    [user],
  )

  const visibleShortcuts = useMemo(
    () => siteShortcuts.filter((item) => !item.hideOnHost || window.location.hostname !== item.hideOnHost),
    [],
  )

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-border px-3">
        <BrandMark collapsed={collapsed} />
      </div>

      {!collapsed && (
        <div className="px-3 pt-3 pb-1">
          <div className="flex items-center justify-between rounded-lg border border-border bg-card/80 px-3 py-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <Server className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              <div className="min-w-0 leading-tight">
                <p className="font-mono text-xs font-medium text-foreground truncate">{server?.hostname ?? 'GyuLab'}</p>
                <p className="text-[11px] text-muted-foreground truncate mt-0.5">{serverUnavailable ? 'Telemetry unavailable' : server?.tailscaleIp || 'Private cloud'}</p>
              </div>
            </div>
            <span className={cn('h-2 w-2 rounded-full shrink-0', !serverUnavailable && server?.status === 'healthy' ? 'bg-status-healthy' : 'bg-muted-foreground')} title={serverUnavailable ? 'Telemetry unavailable' : server?.status ?? 'Unknown'} />
          </div>
        </div>
      )}

      <nav className="flex-1 overflow-y-auto px-3 py-3 space-y-5 overscroll-contain" aria-label="Main navigation">
        {visibleGroups.map((group) => (
          <div key={group.label}>
            {!collapsed && (
              <p className="px-2.5 mb-1.5 text-[11px] font-semibold uppercase tracking-[0.07em] text-muted-foreground/75 select-none">
                {group.label}
              </p>
            )}
            <div className="space-y-1">
              {group.items.map((item) => {
                const Icon = item.icon
                return (
                  <NavLink
                    key={item.path}
                    to={item.path}
                    end={item.path === '/'}
                    onClick={onNavigate}
                    title={collapsed ? item.label : undefined}
                    className={({ isActive }) =>
                      cn(
                        'group flex h-9 items-center justify-between rounded-lg px-2.5 text-[13.5px] font-medium transition-colors',
                        isActive
                          ? 'bg-accent text-foreground shadow-2xs ring-1 ring-border-strong/60'
                          : 'text-muted-foreground hover:bg-accent/55 hover:text-foreground',
                        collapsed && 'justify-center px-0',
                      )
                    }
                  >
                    {({ isActive }) => (
                      <>
                        <span className="flex items-center gap-2.5 min-w-0">
                          <Icon
                            className={cn(
                              'h-4 w-4 shrink-0 transition-colors',
                              isActive ? 'text-primary' : 'text-muted-foreground group-hover:text-foreground',
                            )}
                          />
                          {!collapsed && <span className="truncate">{item.label}</span>}
                        </span>
                        {!collapsed && item.badge && (
                          <span className="rounded-md bg-primary/15 px-1.5 py-0.5 font-mono text-xs font-medium text-primary">
                            {item.badge}
                          </span>
                        )}
                      </>
                    )}
                  </NavLink>
                )
              })}
            </div>
          </div>
        ))}

        {visibleShortcuts.length > 0 && (
          <div>
            {!collapsed && (
              <p className="px-2.5 mb-1.5 text-[11px] font-semibold uppercase tracking-[0.07em] text-muted-foreground/75 select-none">
                Sites
              </p>
            )}
            <div className="space-y-1">
              {visibleShortcuts.map((site) => {
                const Icon = site.icon
                return (
                  <a
                    key={site.url}
                    href={site.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={onNavigate}
                    title={collapsed ? `${site.label} (${site.host})` : site.host}
                    className={cn(
                      'group flex items-center justify-between rounded-lg px-2.5 text-[13.5px] font-medium text-muted-foreground transition-colors hover:bg-accent/55 hover:text-foreground',
                      collapsed ? 'h-9 justify-center px-0' : 'py-1.5',
                    )}
                  >
                    <span className="flex items-center gap-2.5 min-w-0">
                      <Icon className="h-4 w-4 shrink-0 text-muted-foreground group-hover:text-primary transition-colors" />
                      {!collapsed && (
                        <span className="flex flex-col leading-tight min-w-0">
                          <span className="truncate">{site.label}</span>
                          <span className="font-mono text-[10px] text-muted-foreground/75 truncate">{site.host}</span>
                        </span>
                      )}
                    </span>
                    {!collapsed && (
                      <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground/60 group-hover:text-foreground transition-colors" />
                    )}
                  </a>
                )
              })}
            </div>
          </div>
        )}
      </nav>

      <div className="border-t border-border p-3">
        {!collapsed ? (
          <div className="rounded-lg border border-border bg-card/70 px-3 py-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-foreground">Role</span>
              <span className="font-mono text-xs text-muted-foreground">
                {user ? ROLE_LABELS[user.role] : 'Guest'}
              </span>
            </div>
          </div>
        ) : (
          <div
            className="mx-auto flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-card font-mono text-xs font-semibold text-muted-foreground"
            title={user ? ROLE_LABELS[user.role] : 'Guest'}
          >
            {user?.role === 'admin' ? 'A' : 'D'}
          </div>
        )}
      </div>
    </div>
  )
}

export function AppShell() {
  const location = useLocation()
  const navigate = useNavigate()
  const mainRef = useRef<HTMLElement>(null)
  const collapsed = useUIStore((s) => s.sidebarCollapsed)
  const toggleSidebar = useUIStore((s) => s.toggleSidebar)
  const mobileOpen = useUIStore((s) => s.mobileMenuOpen)
  const setMobileOpen = useUIStore((s) => s.setMobileMenuOpen)
  const theme = useUIStore((s) => s.theme)
  const toggleTheme = useUIStore((s) => s.toggleTheme)
  const setCommandPaletteOpen = useUIStore((s) => s.setCommandPaletteOpen)

  const user = useAuthStore((s) => s.session?.user ?? null)
  const clearSession = useAuthStore((s) => s.clearSession)

  // Clean scroll management on route or hash navigation
  useEffect(() => {
    const container = mainRef.current
    if (!container) return
    if (location.hash) {
      const target = container.querySelector(location.hash)
      if (target) {
        target.scrollIntoView({ behavior: 'smooth', block: 'start' })
        return
      }
    }
    container.scrollTo({ top: 0, behavior: 'auto' })
  }, [location.pathname, location.hash])

  const initials = user
    ? user.name
        .split(' ')
        .map((n) => n[0])
        .join('')
        .slice(0, 2)
        .toUpperCase()
    : 'GU'

  const handleLogout = async () => {
    try {
      await authApi.logout()
    } catch {
      // ignore logout errors when backend is unavailable
    }
    clearSession(false)
    toast.success('Signed out')
    navigate('/login', { replace: true })
  }

  const breadcrumbs = useMemo(() => {
    const segments = location.pathname.split('/').filter(Boolean)
    if (segments.length === 0) return [{ label: 'Workspace', path: '/' }, { label: 'Overview', path: '/' }]
    const first = `/${segments[0]}`
    const matched = allNavItems.find((item) => item.path === first)
    const crumbs = [{ label: matched?.group ?? 'Workspace', path: '/' }]
    if (matched) {
      crumbs.push({ label: matched.label, path: matched.path })
    } else if (segments[0] === 'notifications') {
      crumbs.push({ label: 'Notifications', path: '/notifications' })
    }
    if (segments.length > 1) {
      crumbs.push({ label: decodeURIComponent(segments[1]), path: `${first}/${segments[1]}` })
    }
    if (segments.length > 2) {
      crumbs.push({ label: segments[2], path: location.pathname })
    }
    return crumbs
  }, [location.pathname])

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          'hidden md:flex shrink-0 flex-col border-r border-border bg-surface transition-[width] duration-200',
          collapsed ? 'w-[64px]' : 'w-[244px]',
        )}
      >
        <SidebarContent collapsed={collapsed} />
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div className="fixed inset-0 bg-black/60 backdrop-blur-[1px]" onClick={() => setMobileOpen(false)} aria-hidden="true" />
          <aside className="relative z-10 flex h-full w-64 flex-col border-r border-border bg-surface shadow-2xl">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-3.5 rounded-md p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground cursor-pointer"
              aria-label="Close navigation"
            >
              <X className="h-4 w-4" />
            </button>
            <SidebarContent collapsed={false} onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}

      {/* Main area */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-border bg-background/90 px-4 sm:px-6 backdrop-blur-md">
          <div className="flex items-center gap-2 min-w-0">
            <Button
              variant="ghost"
              size="icon-sm"
              className="md:hidden"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
            >
              <Menu className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              className="hidden md:inline-flex"
              onClick={toggleSidebar}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
            </Button>

            <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm min-w-0 overflow-hidden">
              {breadcrumbs.map((crumb, idx) => {
                const isLast = idx === breadcrumbs.length - 1
                return (
                  <span key={`${crumb.path}-${idx}`} className="flex items-center gap-1.5 min-w-0">
                    {idx > 0 && <ChevronRight className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />}
                    {isLast ? (
                      <span className="font-medium text-foreground truncate">{crumb.label}</span>
                    ) : (
                      <Link
                        to={crumb.path}
                        className="text-muted-foreground hover:text-foreground transition-colors truncate"
                      >
                        {crumb.label}
                      </Link>
                    )}
                  </span>
                )
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setCommandPaletteOpen(true)}
              className="hidden sm:flex items-center gap-2.5 h-8 rounded-lg border border-border bg-surface px-3 text-xs text-muted-foreground hover:border-border-strong hover:text-foreground transition-colors cursor-pointer"
            >
              <Search className="h-3.5 w-3.5" />
              <span className="hidden lg:inline">Search resources...</span>
              <kbd className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-[11px]">
                Ctrl K
              </kbd>
            </button>

            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => setCommandPaletteOpen(true)}
              className="sm:hidden"
              aria-label="Search"
            >
              <Search className="h-4 w-4" />
            </Button>

            <Button
              variant="ghost"
              size="icon-sm"
              asChild
              aria-label="Notifications"
              className="relative"
            >
              <Link to="/notifications">
                <Bell className="h-4 w-4" />
                <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-primary ring-2 ring-background" />
              </Link>
            </Button>

            <Button
              variant="ghost"
              size="icon-sm"
              onClick={toggleTheme}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>

            {/* User Profile Menu */}
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  aria-label="User menu"
                  className="flex h-8 items-center gap-2 rounded-full border border-border bg-secondary px-1.5 pr-2.5 font-mono text-xs font-medium text-foreground hover:border-border-strong transition-colors cursor-pointer"
                >
                  <span className="flex h-5 w-5 items-center justify-center rounded-full bg-primary/15 text-[11px] font-semibold text-primary">
                    {initials}
                  </span>
                  <span className="hidden lg:inline text-xs text-muted-foreground">
                    {user ? user.role : 'guest'}
                  </span>
                </button>
              </DropdownMenu.Trigger>

              <DropdownMenu.Portal>
                <DropdownMenu.Content
                  align="end"
                  sideOffset={6}
                  className="z-50 min-w-[236px] rounded-xl border border-border-strong bg-popover p-1.5 text-popover-foreground shadow-xl text-sm"
                >
                  {user && (
                    <div className="px-2.5 py-2 border-b border-border mb-1">
                      <p className="font-medium text-foreground">{user.name}</p>
                      <p className="font-mono text-xs text-muted-foreground">{user.email}</p>
                      <Badge variant="info" className="mt-1.5">
                        {ROLE_LABELS[user.role]}
                      </Badge>
                    </div>
                  )}

                  <DropdownMenu.Item
                    onSelect={() => void handleLogout()}
                    className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm text-status-danger outline-none cursor-pointer hover:bg-accent"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Sign out
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          </div>
        </header>

        <main ref={mainRef} className="flex-1 overflow-y-auto overscroll-contain px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-[1400px]">
            <Outlet />
          </div>
        </main>
      </div>

      <CommandPalette />
    </div>
  )
}
