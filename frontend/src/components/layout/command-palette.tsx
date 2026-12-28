import { ArrowUpRight, CornerDownLeft, FolderGit2, Moon, Search, Sun } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { allNavItems, siteShortcuts } from '@/app/nav-config'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { useProjectsQuery } from '@/features/projects/use-projects'
import { canAccessProject, hasPermission } from '@/lib/permissions'
import { useAuthStore } from '@/stores/auth-store'
import { useUIStore } from '@/stores/ui-store'

export function CommandPalette() {
  const open = useUIStore((s) => s.commandPaletteOpen)
  const setOpen = useUIStore((s) => s.setCommandPaletteOpen)
  const theme = useUIStore((s) => s.theme)
  const toggleTheme = useUIStore((s) => s.toggleTheme)
  const user = useAuthStore((s) => s.session?.user ?? null)
  const navigate = useNavigate()
  const { data: projects = [] } = useProjectsQuery()
  const [query, setQuery] = useState('')

  const handleOpenChange = (next: boolean) => {
    if (!next) setQuery('')
    setOpen(next)
  }

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        if (open) setQuery('')
        setOpen(!open)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, setOpen])

  const q = query.trim().toLowerCase()

  const filteredProjects = useMemo(
    () =>
      projects
        .filter((p) => canAccessProject(user, p.name))
        .filter(
          (p) =>
            !q ||
            p.name.toLowerCase().includes(q) ||
            p.domain.toLowerCase().includes(q) ||
            p.framework.toLowerCase().includes(q),
        ),
    [projects, user, q],
  )

  const filteredNav = useMemo(
    () =>
      allNavItems
        .filter((item) => hasPermission(user, item.requiredPermission))
        .filter((item) => !q || item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q)),
    [user, q],
  )

  const filteredShortcuts = useMemo(
    () =>
      siteShortcuts
        .filter((item) => !item.hideOnHost || window.location.hostname !== item.hideOnHost)
        .filter((item) => !q || item.label.toLowerCase().includes(q) || item.host.toLowerCase().includes(q)),
    [q],
  )

  const go = (path: string) => {
    navigate(path)
    handleOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="p-0 max-w-xl gap-0 overflow-hidden">
        <DialogTitle className="sr-only">Command palette</DialogTitle>
        <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
          <Search className="h-4 w-4 text-muted-foreground shrink-0" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search permitted projects, pages, or actions..."
            autoFocus
            className="w-full bg-transparent text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          <kbd className="hidden sm:inline-flex items-center rounded border border-border bg-secondary px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
            ESC
          </kbd>
        </div>

        <div className="max-h-80 overflow-y-auto overscroll-contain p-2 space-y-2.5">
          {filteredProjects.length > 0 && (
            <div>
              <p className="px-2.5 py-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
                Projects
              </p>
              {filteredProjects.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  onClick={() => go(`/projects/${project.name}`)}
                  className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent cursor-pointer"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <FolderGit2 className="h-4 w-4 text-muted-foreground shrink-0" />
                    <span className="font-mono font-medium text-foreground truncate">{project.name}</span>
                    <span className="text-xs text-muted-foreground truncate hidden sm:inline">{project.domain}</span>
                  </div>
                  <StatusIndicator status={project.status} />
                </button>
              ))}
            </div>
          )}

          {filteredNav.length > 0 && (
            <div>
              <p className="px-2.5 py-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
                Navigation
              </p>
              {filteredNav.map((item) => {
                const Icon = item.icon
                return (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => go(item.path)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent cursor-pointer"
                  >
                    <div className="flex items-center gap-2.5">
                      <Icon className="h-4 w-4 text-muted-foreground shrink-0" />
                      <span className="text-foreground">{item.label}</span>
                      <span className="text-xs text-muted-foreground">{item.group}</span>
                    </div>
                    <CornerDownLeft className="h-3.5 w-3.5 text-muted-foreground/60" />
                  </button>
                )
              })}
            </div>
          )}

          {filteredShortcuts.length > 0 && (
            <div>
              <p className="px-2.5 py-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
                Sites
              </p>
              {filteredShortcuts.map((site) => {
                const Icon = site.icon
                return (
                  <a
                    key={site.url}
                    href={site.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={() => handleOpenChange(false)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Icon className="h-4 w-4 text-muted-foreground shrink-0" />
                      <span className="text-foreground">{site.label}</span>
                      <span className="font-mono text-xs text-muted-foreground truncate">{site.host}</span>
                    </div>
                    <ArrowUpRight className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />
                  </a>
                )
              })}
            </div>
          )}

          <div>
            <p className="px-2.5 py-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Quick Actions
            </p>
            <button
              type="button"
              onClick={() => {
                toggleTheme()
                handleOpenChange(false)
              }}
              className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent cursor-pointer"
            >
              <div className="flex items-center gap-2.5">
                {theme === 'dark' ? (
                  <Sun className="h-4 w-4 text-muted-foreground" />
                ) : (
                  <Moon className="h-4 w-4 text-muted-foreground" />
                )}
                <span>Switch to {theme === 'dark' ? 'Light' : 'Dark'} mode</span>
              </div>
              <span className="font-mono text-xs text-muted-foreground">Theme</span>
            </button>
          </div>

          {filteredProjects.length === 0 && filteredNav.length === 0 && filteredShortcuts.length === 0 && (
            <p className="py-6 text-center text-sm text-muted-foreground">No matching resources found.</p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
