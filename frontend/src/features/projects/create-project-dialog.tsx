import {
  AlertCircle,
  Box,
  Boxes,
  Check,
  Code2,
  Cpu,
  Database,
  FlaskConical,
  GitBranch,
  Globe,
  Layers,
  Loader2,
  Plus,
  Rocket,
  Triangle,
  Zap,
} from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { useCreateProjectMutation, useProjectsQuery } from '@/features/projects/use-projects'
import { siteConfig } from '@/lib/site-config'
import { cn } from '@/lib/utils'
import type { DatabaseEngine, Project, ProjectStage, Visibility } from '@/types/domain'

const frameworkOptions: {
  value: Project['framework']
  label: string
  hint: string
  icon: React.ReactNode
  accent: string
}[] = [
  {
    value: 'FastAPI',
    label: 'FastAPI',
    hint: 'Python Backend & AI API',
    icon: <Zap className="h-4 w-4" />,
    accent: 'text-emerald-400',
  },
  {
    value: 'Static Site',
    label: 'Static Site',
    hint: 'HTML / CSS / JavaScript',
    icon: <Globe className="h-4 w-4" />,
    accent: 'text-amber-400',
  },
  {
    value: 'Static + API',
    label: 'Static + API',
    hint: 'React / Vite + FastAPI',
    icon: <Layers className="h-4 w-4" />,
    accent: 'text-blue-400',
  },
  {
    value: 'Node.js',
    label: 'Node.js',
    hint: 'Express / JavaScript',
    icon: <Boxes className="h-4 w-4" />,
    accent: 'text-green-400',
  },
  {
    value: 'Next.js',
    label: 'Next.js',
    hint: 'React Full-stack / SSR',
    icon: <Triangle className="h-4 w-4" />,
    accent: 'text-zinc-200',
  },
  {
    value: 'Worker',
    label: 'Worker',
    hint: 'Bots / Agents / Automation',
    icon: <Cpu className="h-4 w-4" />,
    accent: 'text-purple-400',
  },
  {
    value: 'PHP',
    label: 'PHP',
    hint: 'PHP Web Application',
    icon: <Code2 className="h-4 w-4" />,
    accent: 'text-indigo-400',
  },
  {
    value: 'Custom Docker',
    label: 'Custom Docker',
    hint: 'Any Language / Framework',
    icon: <Box className="h-4 w-4" />,
    accent: 'text-sky-400',
  },
]

const dbEngines: { value: DatabaseEngine; label: string; version: string; port: number; envPrefix: string }[] = [
  { value: 'postgres', label: 'PostgreSQL', version: '17', port: 5432, envPrefix: 'GYULAB_POSTGRES_' },
  { value: 'mysql', label: 'MySQL', version: '8.4', port: 3306, envPrefix: 'GYULAB_MYSQL_' },
  { value: 'mongodb', label: 'MongoDB', version: '8.0', port: 27017, envPrefix: 'GYULAB_MONGODB_' },
]

const SLUG_REGEX = /^[a-z][a-z0-9-]{1,39}$/
const RESERVED_NAMES = new Set(['admin', 'api', 'main', 'portfolio', 'postgres', 'mysql', 'mongodb', 'ns', 'server', 'db', 'monitor', 'storage', 'staging', 'test', 'ai', 'default', 'pgadmin', 'phpmyadmin', 'mongo-express', 'adminer'])

export function CreateProjectDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const navigate = useNavigate()
  const { data: existingProjects = [] } = useProjectsQuery()
  const createMutation = useCreateProjectMutation()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [framework, setFramework] = useState<Project['framework']>('FastAPI')
  const [stage, setStage] = useState<ProjectStage>('production')
  const [visibility, setVisibility] = useState<Visibility>('private')
  const [internalPort, setInternalPort] = useState('8000')
  const [selectedDbs, setSelectedDbs] = useState<DatabaseEngine[]>(['postgres'])
  const [gitBranch, setGitBranch] = useState('main')
  const [repoUrl, setRepoUrl] = useState('')

  const rawSlug = name.trim().toLowerCase()
  const slugPreview = rawSlug || 'my-project'
  const domainPreview = `${slugPreview}.${siteConfig.internalDomain}`

  const isInvalidSlug = Boolean(rawSlug) && !SLUG_REGEX.test(rawSlug)
  const isReservedSlug = RESERVED_NAMES.has(rawSlug)
  const isDuplicateDomain =
    Boolean(rawSlug) &&
    existingProjects.some(
      (p) => p.name.toLowerCase() === rawSlug || p.domain.toLowerCase() === domainPreview,
    )

  const handleFrameworkChange = (next: Project['framework']) => {
    setFramework(next)
    setInternalPort('8000')
    if (next === 'Static Site') {
      setSelectedDbs([])
    } else if (next === 'FastAPI' || next === 'Static + API') {
      setSelectedDbs((prev) => (prev.length === 0 ? ['postgres'] : prev))
    }
  }

  const toggleDb = (engine: DatabaseEngine) => {
    setSelectedDbs((prev) =>
      prev.includes(engine) ? prev.filter((e) => e !== engine) : [...prev, engine],
    )
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rawSlug || isInvalidSlug || isReservedSlug || isDuplicateDomain || visibility !== 'private' || internalPort !== '8000') return
    const project = await createMutation.mutateAsync({
      name: rawSlug,
      description: description.trim(),
      framework,
      stage,
      visibility,
      internalPort: Number.parseInt(internalPort, 10) || 8000,
      databaseEngine: selectedDbs[0] ?? 'none',
      databaseEngines: selectedDbs,
      gitBranch: gitBranch.trim() || 'main',
      repoUrl: repoUrl.trim() || undefined,
    })
    setName('')
    setDescription('')
    setRepoUrl('')
    setSelectedDbs(['postgres'])
    onOpenChange(false)
    navigate(`/projects/${project.name}`)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[580px] p-0 gap-0 overflow-hidden">
        {/* Clean Header */}
        <DialogHeader className="shrink-0 px-6 pt-6 pb-4 border-b border-border">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-primary/30 bg-primary/12 text-primary">
              <Plus className="h-4 w-4" />
            </div>
            <div>
              <DialogTitle>Create Project</DialogTitle>
              <DialogDescription className="text-xs mt-0.5">
                Configure an isolated application container, internal HTTPS domain, and database bridges.
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        {/* Scrollable Form Body */}
        <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-1 min-h-0 flex-col overflow-hidden">
          <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain px-6 py-5 space-y-5 text-sm">
            {/* 1. Seamless Domain Input */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label htmlFor="proj-name" className="text-xs font-medium text-foreground">
                  Project Name &amp; Internal Domain
                </label>
                <span className="font-mono text-[11px] text-muted-foreground">TLSv1.3 Auto-issued</span>
              </div>
              <div
                className={cn(
                  'flex items-center h-10 w-full rounded-lg border bg-background px-3 transition-all focus-within:ring-2',
                  isDuplicateDomain || isInvalidSlug || isReservedSlug
                    ? 'border-status-danger focus-within:border-status-danger focus-within:ring-status-danger/20'
                    : 'border-input focus-within:border-primary focus-within:ring-primary/20',
                )}
              >
                <Globe className="h-4 w-4 text-muted-foreground shrink-0 mr-2" />
                <span className="font-mono text-xs text-muted-foreground select-none">https://</span>
                <input
                  id="proj-name"
                  value={name}
                  onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))}
                  placeholder="my-project"
                  className="flex-1 min-w-0 h-full bg-transparent px-1 font-mono text-sm font-medium text-foreground placeholder:text-muted-foreground/50 focus:outline-none"
                  autoComplete="off"
                  required
                />
                <span className="rounded-md bg-surface border border-border px-2 py-0.5 font-mono text-xs text-muted-foreground select-none shrink-0">
                  .{siteConfig.internalDomain}
                </span>
              </div>
              {isDuplicateDomain ? (
                <p className="flex items-center gap-1.5 text-xs text-status-danger">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>
                    <span className="font-mono font-semibold">{domainPreview}</span> is already registered.
                  </span>
                </p>
              ) : isReservedSlug ? (
                <p className="text-xs text-status-danger">This name is reserved by the Core Engine.</p>
              ) : isInvalidSlug ? (
                <p className="flex items-center gap-1.5 text-xs text-status-danger">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>Use 2–40 lowercase letters, numbers, or dashes, starting with a letter.</span>
                </p>
              ) : (
                <p className="text-xs text-muted-foreground">
                  2–40 lowercase letters, numbers, and dashes, starting with a letter.
                </p>
              )}
            </div>

            {/* 1.5 Project Stage (Production vs Test) */}
            <div className="space-y-2">
              <span className="block text-xs font-medium text-foreground">Project Purpose</span>
              <div className="grid grid-cols-2 gap-2">
                {([
                  {
                    value: 'production' as const,
                    label: 'Production',
                    hint: 'Real service hosted on server',
                    icon: <Rocket className="h-4 w-4 text-blue-400" />,
                  },
                  {
                    value: 'test' as const,
                    label: 'Test',
                    hint: 'Temporary experiment / sandbox',
                    icon: <FlaskConical className="h-4 w-4 text-amber-400" />,
                  },
                ]).map((opt) => {
                  const active = stage === opt.value
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setStage(opt.value)}
                      className={cn(
                        'flex items-center gap-2.5 rounded-lg border px-3 py-2 text-left transition-all cursor-pointer',
                        active
                          ? 'border-primary bg-primary/[0.08] text-foreground'
                          : 'border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:text-foreground',
                      )}
                    >
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border bg-background">
                        {opt.icon}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-semibold text-foreground leading-tight">{opt.label}</p>
                        <p className="text-[11px] text-muted-foreground truncate mt-0.5">{opt.hint}</p>
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* 2. Hosting Environment Cards */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="block text-xs font-medium text-foreground">Hosting Environment</span>
                <span className="font-mono text-[11px] text-muted-foreground">8 Templates · Common Engine</span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {frameworkOptions.map((opt) => {
                  const active = framework === opt.value
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => handleFrameworkChange(opt.value)}
                      className={cn(
                        'relative flex items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-all cursor-pointer',
                        active
                          ? 'border-primary bg-primary/[0.08] text-foreground shadow-2xs'
                          : 'border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:bg-surface hover:text-foreground',
                      )}
                    >
                      <div
                        className={cn(
                          'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border transition-colors',
                          active
                            ? 'border-primary/40 bg-primary/15 text-primary'
                            : cn('border-border bg-background', opt.accent),
                        )}
                      >
                        {opt.icon}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-semibold text-foreground leading-tight">{opt.label}</p>
                        <p className="text-[11px] text-muted-foreground truncate mt-0.5">{opt.hint}</p>
                      </div>
                      <div
                        className={cn(
                          'flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors',
                          active ? 'border-primary bg-primary text-primary-foreground' : 'border-border-strong bg-transparent',
                        )}
                      >
                        {active && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* 3. Service Metadata & Runtime Config */}
            <div className="space-y-3 rounded-xl border border-border bg-surface/40 p-4">
              <div className="space-y-1.5">
                <label htmlFor="proj-desc" className="block text-xs font-medium text-muted-foreground">
                  Description
                </label>
                <Input
                  id="proj-desc"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Short summary of what this service runs"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="space-y-1.5">
                  <label htmlFor="proj-visibility" className="block text-xs font-medium text-muted-foreground">
                    Visibility
                  </label>
                  <Select
                    id="proj-visibility"
                    value={visibility}
                    onChange={(e) => setVisibility(e.target.value as Visibility)}
                    className="w-full"
                  >
                    <option value="private">Private (Tailscale)</option>
                    <option value="public" disabled>Public (Unavailable)</option>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="proj-port" className="block text-xs font-medium text-muted-foreground">
                    Internal Port
                  </label>
                  <Input
                    id="proj-port"
                    type="number"
                    min={1}
                    max={65535}
                    value={internalPort}
                    readOnly
                    onChange={(e) => setInternalPort(e.target.value)}
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="proj-branch" className="block text-xs font-medium text-muted-foreground">
                    Git Branch
                  </label>
                  <Input
                    id="proj-branch"
                    value={gitBranch}
                    onChange={(e) => setGitBranch(e.target.value)}
                    className="font-mono"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label htmlFor="proj-repo" className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                  <GitBranch className="h-3.5 w-3.5" />
                  <span>GitHub Repository URL</span>
                  <span className="font-normal text-muted-foreground/70">(optional metadata)</span>
                </label>
                <Input
                  id="proj-repo"
                  type="url"
                  value={repoUrl}
                  onChange={(e) => setRepoUrl(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                  className="font-mono"
                />
              </div>
            </div>

            {/* 4. Custom Toggle Cards for Multi-DB Provisioning */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-foreground flex items-center gap-1.5">
                  <Database className="h-3.5 w-3.5 text-primary" />
                  Isolated Databases
                </span>
                <Badge variant={selectedDbs.length > 0 ? 'primary' : 'outline'} className="font-mono">
                  {selectedDbs.length === 0 ? 'None' : `${selectedDbs.length} selected`}
                </Badge>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                {dbEngines.map((db) => {
                  const checked = selectedDbs.includes(db.value)
                  return (
                    <button
                      key={db.value}
                      type="button"
                      onClick={() => toggleDb(db.value)}
                      className={cn(
                        'flex items-center justify-between gap-2 rounded-lg border px-3 py-2.5 text-left transition-all cursor-pointer',
                        checked
                          ? 'border-primary bg-primary/[0.08] text-foreground shadow-2xs'
                          : 'border-border bg-surface/60 text-muted-foreground hover:border-border-strong hover:bg-surface hover:text-foreground',
                      )}
                    >
                      <div className="min-w-0">
                        <p className="text-xs font-semibold text-foreground leading-tight">{db.label}</p>
                        <p className="font-mono text-[11px] text-muted-foreground mt-0.5">
                          v{db.version} · :{db.port}
                        </p>
                      </div>
                      <div
                        className={cn(
                          'flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors',
                          checked ? 'border-primary bg-primary text-primary-foreground' : 'border-border-strong bg-background',
                        )}
                      >
                        {checked && <Check className="h-3 w-3 stroke-[3]" />}
                      </div>
                    </button>
                  )
                })}
              </div>

              {selectedDbs.length > 0 && (
                <div className="rounded-lg border border-border bg-surface/70 px-3 py-2.5 space-y-1.5">
                  {selectedDbs.map((eng) => {
                    const meta = dbEngines.find((d) => d.value === eng)!
                    return (
                      <div key={eng} className="flex items-center justify-between gap-2 font-mono text-[11px]">
                        <span className="text-muted-foreground truncate">
                          gyulab-db-{slugPreview}-{eng}
                        </span>
                        <span className="rounded bg-background border border-border px-1.5 py-0.5 text-foreground shrink-0">
                          {meta.envPrefix}*
                        </span>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          </div>

          {/* Grounded Footer */}
          <DialogFooter className="shrink-0 px-6 py-4 border-t border-border bg-surface/40">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!rawSlug || isInvalidSlug || isReservedSlug || isDuplicateDomain || createMutation.isPending}>
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Create Project
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
