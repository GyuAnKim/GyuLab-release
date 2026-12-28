import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ClipboardPaste,
  Code2,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  Globe,
  Heart,
  Image as ImageIcon,
  Loader2,
  RotateCcw,
  Save,
  Settings2,
  Sparkles,
  Star,
  Trash2,
  Upload,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { usePermission } from '@/components/auth/permission-guard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import type {
  Project,
  ProjectShowcaseConfig,
  ShowcaseAccentColor,
  ShowcaseCategory,
  ShowcaseSiteSettings,
} from '@/types/domain'

const ACCENT_SWATCHES: Record<ShowcaseAccentColor, string> = {
  blue: 'bg-blue-500',
  emerald: 'bg-emerald-500',
  violet: 'bg-violet-500',
  amber: 'bg-amber-500',
  rose: 'bg-rose-500',
  cyan: 'bg-cyan-500',
  indigo: 'bg-indigo-500',
  slate: 'bg-slate-400',
}

const ACCENT_GRADIENTS: Record<ShowcaseAccentColor, string> = {
  blue: 'from-blue-500/30 via-sky-500/15 to-transparent',
  emerald: 'from-emerald-500/30 via-teal-500/15 to-transparent',
  violet: 'from-violet-500/30 via-fuchsia-500/15 to-transparent',
  amber: 'from-amber-500/30 via-orange-500/15 to-transparent',
  rose: 'from-rose-500/30 via-pink-500/15 to-transparent',
  cyan: 'from-cyan-500/30 via-blue-500/15 to-transparent',
  indigo: 'from-indigo-500/30 via-violet-500/15 to-transparent',
  slate: 'from-slate-500/30 via-zinc-500/15 to-transparent',
}

const ACCENT_BARS: Record<ShowcaseAccentColor, string> = {
  blue: 'from-blue-500 to-sky-400',
  emerald: 'from-emerald-500 to-teal-400',
  violet: 'from-violet-500 to-fuchsia-400',
  amber: 'from-amber-500 to-orange-400',
  rose: 'from-rose-500 to-pink-400',
  cyan: 'from-cyan-500 to-blue-400',
  indigo: 'from-indigo-500 to-violet-400',
  slate: 'from-slate-500 to-zinc-400',
}

interface DraftState {
  enabled: boolean
  displayTitle: string
  tagline: string
  description: string
  category: ShowcaseCategory
  tagsText: string
  showRepo: boolean
  repoUrl: string
  showDocs: boolean
  docsLabel: string
  docsUrl: string
  externalUrl: string
  featured: boolean
  accentColor: ShowcaseAccentColor
}

interface SiteDraftState {
  title: string
  heroHeadline: string
  subtitle: string
  homeLabel: string
  homeUrl: string
}

function toDraft(cfg: ProjectShowcaseConfig): DraftState {
  return {
    enabled: cfg.enabled,
    displayTitle: cfg.displayTitle,
    tagline: cfg.tagline,
    description: cfg.description,
    category: cfg.category,
    tagsText: cfg.tags.join(', '),
    showRepo: cfg.showRepo,
    repoUrl: cfg.repoUrl,
    showDocs: cfg.showDocs,
    docsLabel: cfg.docsLabel || 'Docs',
    docsUrl: cfg.docsUrl,
    externalUrl: cfg.externalUrl,
    featured: cfg.featured,
    accentColor: cfg.accentColor,
  }
}

function toSiteDraft(site: ShowcaseSiteSettings): SiteDraftState {
  return {
    title: site.title,
    heroHeadline: site.heroHeadline,
    subtitle: site.subtitle,
    homeLabel: site.homeLabel,
    homeUrl: site.homeUrl,
  }
}

function parseTags(raw: string): string[] {
  return raw
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
    .slice(0, 8)
}

async function optimizeScreenshotBlob(file: Blob): Promise<Blob> {
  // Downscale large screenshots client-side so uploads stay crisp (< 300 KB) and fast
  const MAX_W = 1440
  const MAX_H = 900
  const bitmap = await createImageBitmap(file)
  try {
    const scale = Math.min(1, MAX_W / bitmap.width, MAX_H / bitmap.height)
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))
    if (scale === 1 && file.size <= 450 * 1024 && ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
      return file
    }
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.drawImage(bitmap, 0, 0, width, height)
    const webp = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/webp', 0.88))
    if (webp && webp.size > 0 && webp.size <= 3 * 1024 * 1024) return webp
    const jpeg = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.86))
    if (jpeg && jpeg.size > 0 && jpeg.size <= 3 * 1024 * 1024) return jpeg
    return file
  } finally {
    bitmap.close()
  }
}

export function ProjectShowcaseCard({
  project,
  onOpenDomainsTab,
}: {
  project: Project
  onOpenDomainsTab?: () => void
}) {
  const qc = useQueryClient()
  const canManage = usePermission('projects:manage')
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const [draft, setDraft] = useState<DraftState | null>(null)
  const [siteDraft, setSiteDraft] = useState<SiteDraftState | null>(null)
  const [siteOpen, setSiteOpen] = useState(false)
  const [dragOver, setDragOver] = useState(false)

  const { data: config, isLoading, isError } = useQuery({
    queryKey: ['project-showcase', project.name],
    queryFn: () => resourcesApi.getProjectShowcase(project.name),
    enabled: canManage,
  })

  const { data: siteSettings } = useQuery({
    queryKey: ['showcase-site-settings'],
    queryFn: () => resourcesApi.getShowcaseSiteSettings(),
    enabled: canManage,
  })

  useEffect(() => {
    if (config && draft === null) {
      setDraft(toDraft(config))
    }
  }, [config, draft])

  useEffect(() => {
    if (siteSettings && siteDraft === null) {
      setSiteDraft(toSiteDraft(siteSettings))
    }
  }, [siteSettings, siteDraft])

  const saveMutation = useMutation({
    mutationFn: (state: DraftState) =>
      resourcesApi.updateProjectShowcase(project.name, {
        enabled: state.enabled,
        displayTitle: state.displayTitle.trim(),
        tagline: state.tagline.trim(),
        description: state.description.trim(),
        category: state.category,
        tags: parseTags(state.tagsText),
        showRepo: state.showRepo,
        repoUrl: state.repoUrl.trim(),
        showDocs: state.showDocs,
        docsLabel: state.docsLabel.trim() || 'Docs',
        docsUrl: state.docsUrl.trim(),
        externalUrl: state.externalUrl.trim(),
        featured: state.featured,
        accentColor: state.accentColor,
      }),
    onSuccess: (updated) => {
      setDraft(toDraft(updated))
      qc.setQueryData(['project-showcase', project.name], updated)
      toast.success(
        updated.eligible
          ? `Updated on ${updated.showcaseHost}`
          : updated.enabled
            ? 'Showcase settings saved (awaiting Open Public share or External URL)'
            : 'Saved (hidden from public showcase)',
      )
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const uploadThumbMutation = useMutation({
    mutationFn: async (rawFile: Blob) => {
      if (!rawFile.type.startsWith('image/')) {
        throw new Error('Select or paste a PNG, JPEG, or WebP image.')
      }
      const optimized = await optimizeScreenshotBlob(rawFile)
      if (optimized.size > 3 * 1024 * 1024) {
        throw new Error('Image is still larger than 3 MB after optimization.')
      }
      return resourcesApi.uploadProjectShowcaseThumbnail(project.name, optimized)
    },
    onSuccess: (updated) => {
      qc.setQueryData(['project-showcase', project.name], updated)
      toast.success('Website screenshot uploaded')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const deleteThumbMutation = useMutation({
    mutationFn: () => resourcesApi.deleteProjectShowcaseThumbnail(project.name),
    onSuccess: (updated) => {
      qc.setQueryData(['project-showcase', project.name], updated)
      toast.success('Thumbnail removed')
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const saveSiteMutation = useMutation({
    mutationFn: (state: SiteDraftState) =>
      resourcesApi.updateShowcaseSiteSettings({
        title: state.title.trim(),
        heroHeadline: state.heroHeadline.trim(),
        subtitle: state.subtitle.trim(),
        homeLabel: state.homeLabel.trim(),
        homeUrl: state.homeUrl.trim(),
      }),
    onSuccess: (updated) => {
      setSiteDraft(toSiteDraft(updated))
      qc.setQueryData(['showcase-site-settings'], updated)
      toast.success(`Updated ${updated.host} site settings`)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const handleImageFile = useCallback(
    (file: File | Blob | null | undefined) => {
      if (!file || uploadThumbMutation.isPending) return
      uploadThumbMutation.mutate(file)
    },
    [uploadThumbMutation],
  )

  // Support Ctrl+V image paste while on the Showcase tab
  useEffect(() => {
    if (!canManage) return
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items
      if (!items) return
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          const blob = item.getAsFile()
          if (blob) {
            e.preventDefault()
            handleImageFile(blob)
            return
          }
        }
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [canManage, handleImageFile])

  const savedDraft = useMemo(() => (config ? toDraft(config) : null), [config])
  const form = draft ?? savedDraft
  const isDirty = useMemo(() => {
    if (!form || !savedDraft) return false
    return JSON.stringify(form) !== JSON.stringify(savedDraft)
  }, [form, savedDraft])

  const savedSiteDraft = useMemo(() => (siteSettings ? toSiteDraft(siteSettings) : null), [siteSettings])
  const siteForm = siteDraft ?? savedSiteDraft
  const isSiteDirty = useMemo(() => {
    if (!siteForm || !savedSiteDraft) return false
    return JSON.stringify(siteForm) !== JSON.stringify(savedSiteDraft)
  }, [siteForm, savedSiteDraft])

  if (!canManage) return null

  const previewTitle = form?.displayTitle.trim() || project.name
  const previewTagline = form?.tagline.trim() || project.description || 'Live web application hosted on GyuLab.'
  const previewTags = parseTags(form?.tagsText ?? '')
  const previewHost = (() => {
    const candidate = config?.liveUrl || form?.externalUrl.trim() || `https://${project.domain}`
    try {
      return new URL(candidate).host
    } catch {
      return project.domain || project.name
    }
  })()

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      {/* Left: Project Showcase Editor */}
      <Card className="lg:col-span-7">
        <CardHeader className="flex-wrap gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <CardTitle className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" />
              Project Showcase Card
            </CardTitle>
            {config && (
              <Badge variant={config.eligible ? 'healthy' : config.enabled ? 'warning' : 'default'}>
                {config.eligible ? 'Listed Live' : config.enabled ? 'Pending Public URL' : 'Hidden'}
              </Badge>
            )}
            {isDirty && <Badge variant="warning">Unsaved changes</Badge>}
          </div>
          {config && (
            <a
              href={config.showcaseUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
            >
              Open {config.showcaseHost}
              <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </CardHeader>

        <CardContent className="space-y-5">
          {isLoading && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground py-3">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading showcase settings...
            </div>
          )}

          {isError && (
            <p className="text-xs text-status-danger">Failed to load showcase settings for this project.</p>
          )}

          {config && form && (
            <>
              {(project.stage ?? 'production') === 'test' && (
                <div className="rounded-lg border border-status-warning/35 bg-status-warning/10 px-3.5 py-2.5 text-xs flex items-start gap-2.5 text-foreground">
                  <AlertTriangle className="h-4 w-4 text-status-warning shrink-0 mt-0.5" />
                  <p>
                    This project is currently tagged as <span className="font-semibold">Test</span>. Double-check before publishing it on{' '}
                    <span className="font-mono">{config.showcaseHost}</span>, or click the <span className="font-semibold">Test</span> badge in the header to promote it to Production.
                  </p>
                </div>
              )}

              {/* Visibility Status Banner */}
              <div
                className={cn(
                  'rounded-lg border px-3.5 py-2.5 text-xs flex items-start justify-between gap-3',
                  config.eligible
                    ? 'border-status-healthy/30 bg-status-healthy/5 text-foreground'
                    : config.enabled
                      ? 'border-status-warning/30 bg-status-warning/5 text-foreground'
                      : 'border-border bg-surface text-muted-foreground',
                )}
              >
                <div className="flex items-start gap-2.5 min-w-0">
                  {config.eligible ? (
                    <CheckCircle2 className="h-4 w-4 text-status-healthy shrink-0 mt-0.5" />
                  ) : config.enabled ? (
                    <AlertTriangle className="h-4 w-4 text-status-warning shrink-0 mt-0.5" />
                  ) : (
                    <EyeOff className="h-4 w-4 text-muted-foreground shrink-0 mt-0.5" />
                  )}
                  <div className="space-y-0.5 min-w-0">
                    {config.eligible ? (
                      <>
                        <p className="font-medium text-foreground">
                          Live on <span className="font-mono">{config.showcaseHost}</span>
                        </p>
                        <p className="text-muted-foreground break-all">
                          <a
                            href={config.liveUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-mono text-primary hover:underline"
                          >
                            {config.liveUrl}
                          </a>{' '}
                          ({config.publicationSource === 'gyulab' ? 'Open Public Share' : 'External URL'})
                        </p>
                      </>
                    ) : (
                      <p>{config.eligibilityReason}</p>
                    )}
                  </div>
                </div>
                {!config.eligible && onOpenDomainsTab && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2.5 text-xs shrink-0"
                    onClick={onOpenDomainsTab}
                  >
                    Domains
                  </Button>
                )}
              </div>

              {/* Opt-in & Featured */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="flex items-start gap-3 rounded-lg border border-border bg-surface p-3 cursor-pointer select-none hover:border-primary/40 transition-colors">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={form.enabled}
                    onChange={(e) => setDraft({ ...form, enabled: e.target.checked })}
                  />
                  <div className="space-y-0.5">
                    <p className="text-sm font-medium text-foreground">List on {config.showcaseHost}</p>
                    <p className="text-xs text-muted-foreground">
                      Only visible while Open Public Share or External URL is active.
                    </p>
                  </div>
                </label>

                <label className="flex items-start gap-3 rounded-lg border border-border bg-surface p-3 cursor-pointer select-none hover:border-primary/40 transition-colors">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={form.featured}
                    onChange={(e) => setDraft({ ...form, featured: e.target.checked })}
                  />
                  <div className="space-y-0.5">
                    <p className="text-sm font-medium text-foreground inline-flex items-center gap-1.5">
                      <Star className="h-3.5 w-3.5 text-amber-400" />
                      Pin as Featured
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Highlight this project at the top of the catalog.
                    </p>
                  </div>
                </label>
              </div>

              {/* Website Screenshot Upload */}
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <label className="block text-xs font-medium text-muted-foreground">
                    Website Screenshot <span className="text-[11px] opacity-70">(16:9 recommended · PNG/JPG/WebP)</span>
                  </label>
                  <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                    <ClipboardPaste className="h-3 w-3" />
                    Tip: Press <kbd className="rounded bg-surface border border-border px-1 font-mono text-[10px]">Ctrl+V</kbd> to paste screenshot
                  </span>
                </div>

                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    handleImageFile(e.target.files?.[0])
                    e.currentTarget.value = ''
                  }}
                />

                <div
                  onDragOver={(e) => {
                    e.preventDefault()
                    setDragOver(true)
                  }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setDragOver(false)
                    handleImageFile(e.dataTransfer.files?.[0])
                  }}
                  className={cn(
                    'rounded-xl border border-dashed p-3.5 transition-colors',
                    dragOver
                      ? 'border-primary bg-primary/5'
                      : 'border-border bg-surface/60 hover:border-primary/40',
                  )}
                >
                  {config.hasThumbnail && config.adminThumbnailUrl ? (
                    <div className="flex flex-col sm:flex-row sm:items-center gap-3.5">
                      <img
                        src={config.adminThumbnailUrl}
                        alt={`${previewTitle} screenshot`}
                        className="w-full sm:w-44 aspect-video rounded-lg object-cover border border-border bg-background shrink-0"
                      />
                      <div className="space-y-2 min-w-0 flex-1">
                        <p className="text-xs font-medium text-foreground">Thumbnail active</p>
                        <p className="text-xs text-muted-foreground">
                          Displayed at the top of this project&apos;s card on{' '}
                          <span className="font-mono">{config.showcaseHost}</span>. Drag a new image or press{' '}
                          <span className="font-mono">Ctrl+V</span> to replace it.
                        </p>
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={uploadThumbMutation.isPending}
                            onClick={() => fileInputRef.current?.click()}
                          >
                            {uploadThumbMutation.isPending ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Upload className="h-3.5 w-3.5" />
                            )}
                            Replace Image
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={deleteThumbMutation.isPending}
                            onClick={() => deleteThumbMutation.mutate()}
                          >
                            {deleteThumbMutation.isPending ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5" />
                            )}
                            Remove
                          </Button>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 py-1">
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="h-10 w-10 rounded-lg border border-border bg-background flex items-center justify-center shrink-0">
                          {uploadThumbMutation.isPending ? (
                            <Loader2 className="h-4 w-4 animate-spin text-primary" />
                          ) : (
                            <ImageIcon className="h-4 w-4 text-muted-foreground" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="text-xs font-medium text-foreground">
                            Drop a website screenshot here, or press Ctrl+V
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            Automatically resized for crisp 16:9 showcase cards (max 3 MB).
                          </p>
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={uploadThumbMutation.isPending}
                        onClick={() => fileInputRef.current?.click()}
                        className="shrink-0"
                      >
                        <Upload className="h-3.5 w-3.5" />
                        Upload Image
                      </Button>
                    </div>
                  )}
                </div>
              </div>

              {/* Title + Category (cleanly aligned 2-column grid) */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Display Title</label>
                  <Input
                    value={form.displayTitle}
                    onChange={(e) => setDraft({ ...form, displayTitle: e.target.value })}
                    placeholder={project.name}
                    maxLength={80}
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Category</label>
                  <Select
                    className="w-full"
                    value={form.category}
                    onChange={(e) => setDraft({ ...form, category: e.target.value as ShowcaseCategory })}
                  >
                    {config.categories.map((cat) => (
                      <option key={cat} value={cat}>
                        {cat}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="block text-xs font-medium text-muted-foreground">
                  One-line Tagline <span className="text-[11px] opacity-70">(max 160 chars)</span>
                </label>
                <Input
                  value={form.tagline}
                  onChange={(e) => setDraft({ ...form, tagline: e.target.value })}
                  placeholder={project.description || 'Short summary displayed on the showcase card'}
                  maxLength={160}
                />
              </div>

              <div className="space-y-1.5">
                <label className="block text-xs font-medium text-muted-foreground">
                  Detailed Description <span className="text-[11px] opacity-70">(shown in card detail modal)</span>
                </label>
                <textarea
                  value={form.description}
                  onChange={(e) => setDraft({ ...form, description: e.target.value })}
                  rows={3}
                  maxLength={1000}
                  placeholder="What does this project do, what stack powers it, and what should visitors try?"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 resize-y"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">
                    Tech Stack Tags <span className="text-[11px] opacity-70">(comma separated, max 8)</span>
                  </label>
                  <Input
                    value={form.tagsText}
                    onChange={(e) => setDraft({ ...form, tagsText: e.target.value })}
                    placeholder="React, FastAPI, PostgreSQL"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Card Accent Color</label>
                  <div className="flex items-center gap-2 h-9">
                    {config.accentColors.map((color) => (
                      <button
                        key={color}
                        type="button"
                        title={color}
                        onClick={() => setDraft({ ...form, accentColor: color })}
                        className={cn(
                          'h-6 w-6 rounded-full transition-transform cursor-pointer',
                          ACCENT_SWATCHES[color],
                          form.accentColor === color
                            ? 'ring-2 ring-offset-2 ring-offset-background ring-foreground scale-110'
                            : 'opacity-70 hover:opacity-100',
                        )}
                      />
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">
                    External Public URL <span className="text-[11px] opacity-70">(optional)</span>
                  </label>
                  <Input
                    value={form.externalUrl}
                    onChange={(e) => setDraft({ ...form, externalUrl: e.target.value })}
                    placeholder="https://demo.example.com"
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <label className="block text-xs font-medium text-muted-foreground">Public GitHub URL</label>
                    <label className="inline-flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={form.showRepo}
                        onChange={(e) => setDraft({ ...form, showRepo: e.target.checked })}
                      />
                      Show repo link
                    </label>
                  </div>
                  <Input
                    value={form.repoUrl}
                    onChange={(e) => setDraft({ ...form, repoUrl: e.target.value })}
                    disabled={!form.showRepo}
                    placeholder={config.detectedRepoUrl || 'https://github.com/owner/repo'}
                  />
                </div>
              </div>

              {/* Docs / Extra Link (appears to the left of Source button) */}
              <div className="rounded-lg border border-border bg-surface/60 p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-medium text-foreground">Docs / Extra Link</p>
                    <p className="text-[11px] text-muted-foreground">
                      Adds a link button to the left of Source (e.g. Docs, Notion, Blog, Slides).
                    </p>
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={form.showDocs}
                      onChange={(e) => setDraft({ ...form, showDocs: e.target.checked })}
                    />
                    Show link button
                  </label>
                </div>

                {form.showDocs && (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
                    <div className="space-y-1">
                      <label className="block text-[11px] font-medium text-muted-foreground">Button Label</label>
                      <Input
                        value={form.docsLabel}
                        onChange={(e) => setDraft({ ...form, docsLabel: e.target.value })}
                        placeholder="Docs"
                        maxLength={24}
                      />
                    </div>
                    <div className="sm:col-span-2 space-y-1">
                      <label className="block text-[11px] font-medium text-muted-foreground">Link URL</label>
                      <Input
                        value={form.docsUrl}
                        onChange={(e) => setDraft({ ...form, docsUrl: e.target.value })}
                        placeholder="https://notion.so/... or https://docs.example.com/..."
                      />
                    </div>
                  </div>
                )}
              </div>

              {/* Action Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3.5">
                <div className="flex items-center gap-3 text-xs text-muted-foreground">
                  <span className="inline-flex items-center gap-1 tabular-nums">
                    <Eye className="h-3.5 w-3.5" />
                    {config.visits.toLocaleString()} visits
                  </span>
                  <span className="inline-flex items-center gap-1 tabular-nums">
                    <Heart className="h-3.5 w-3.5" />
                    {config.likes.toLocaleString()} likes
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  {isDirty && savedDraft && (
                    <Button
                      variant="outline"
                      disabled={saveMutation.isPending}
                      onClick={() => setDraft(savedDraft)}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      Reset
                    </Button>
                  )}
                  <Button
                    onClick={() => saveMutation.mutate(form)}
                    disabled={saveMutation.isPending || (config.configured && !isDirty)}
                  >
                    {saveMutation.isPending ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Save className="h-4 w-4" />
                    )}
                    {config.configured ? 'Update Showcase' : 'Save Showcase'}
                  </Button>
                </div>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      {/* Right: Live Card Preview + Site Settings */}
      <div className="lg:col-span-5 space-y-4 lg:sticky lg:top-4">
        {config && form && (
          <Card className="overflow-hidden">
            <CardHeader className="py-3">
              <CardTitle className="text-sm flex items-center gap-2">
                <Globe className="h-4 w-4 text-primary" />
                Live Card Preview
              </CardTitle>
              <Badge variant="outline" className="font-mono text-[11px]">
                {config.showcaseHost}
              </Badge>
            </CardHeader>
            <CardContent className="pt-0">
              <div className="rounded-xl border border-border bg-background overflow-hidden shadow-xs">
                <div className={cn('h-1 w-full bg-gradient-to-r', ACCENT_BARS[form.accentColor])} />
                {config.hasThumbnail && config.adminThumbnailUrl ? (
                  <div className="aspect-video w-full overflow-hidden border-b border-border bg-surface">
                    <img
                      src={config.adminThumbnailUrl}
                      alt={`${previewTitle} preview`}
                      className="h-full w-full object-cover"
                    />
                  </div>
                ) : (
                  <div
                    className={cn(
                      'aspect-[16/7] w-full border-b border-border bg-gradient-to-br flex items-center justify-center px-4',
                      ACCENT_GRADIENTS[form.accentColor],
                    )}
                  >
                    <span className="font-mono text-xs text-muted-foreground truncate">{previewHost}</span>
                  </div>
                )}

                <div className="p-4 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="outline" className="text-[11px]">
                      {form.category}
                    </Badge>
                    <div className="flex items-center gap-1.5">
                      {form.featured && <Star className="h-3.5 w-3.5 text-amber-400 fill-current" />}
                      <span className="inline-flex items-center gap-1 rounded-full bg-status-healthy/10 px-2 py-0.5 text-[11px] font-medium text-status-healthy">
                        <span className="h-1.5 w-1.5 rounded-full bg-status-healthy" />
                        Live
                      </span>
                    </div>
                  </div>

                  <div className="inline-flex items-center gap-1 font-mono text-[11px] text-muted-foreground">
                    <span>{previewHost}</span>
                    <ArrowUpRight className="h-3 w-3" />
                  </div>

                  <div className="space-y-1">
                    <p className="text-sm font-semibold text-foreground">{previewTitle}</p>
                    <p className="text-xs text-muted-foreground line-clamp-2">{previewTagline}</p>
                  </div>

                  {previewTags.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {previewTags.slice(0, 4).map((tag) => (
                        <span
                          key={tag}
                          className="rounded bg-surface border border-border px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="flex items-center justify-end gap-1.5 border-t border-border/70 pt-2.5">
                    {form.showDocs && form.docsUrl.trim() && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                        <FileText className="h-2.5 w-2.5" />
                        {form.docsLabel.trim() || 'Docs'}
                      </span>
                    )}
                    {form.showRepo && (form.repoUrl.trim() || config.detectedRepoUrl) && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                        <Code2 className="h-2.5 w-2.5" />
                        Source
                      </span>
                    )}
                    <span className="inline-flex items-center gap-0.5 rounded-full bg-foreground px-2.5 py-0.5 text-[10px] font-medium text-background">
                      Visit
                      <ArrowUpRight className="h-2.5 w-2.5" />
                    </span>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Global Site Settings */}
        {siteSettings && siteForm && (
          <Card className="overflow-hidden">
            <CardHeader className="py-3">
              <button
                type="button"
                onClick={() => setSiteOpen((v) => !v)}
                className="flex items-center gap-2 text-left cursor-pointer"
              >
                <Settings2 className="h-4 w-4 text-muted-foreground" />
                <CardTitle className="text-sm">Site Branding ({siteSettings.host})</CardTitle>
                {isSiteDirty && <Badge variant="warning">Unsaved</Badge>}
                <ChevronDown
                  className={cn('h-4 w-4 text-muted-foreground transition-transform', siteOpen && 'rotate-180')}
                />
              </button>
            </CardHeader>
            {siteOpen && (
              <CardContent className="space-y-3 pt-0 border-t border-border/60 mt-1 pt-3">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Site Title</label>
                  <Input
                    value={siteForm.title}
                    onChange={(e) => setSiteDraft({ ...siteForm, title: e.target.value })}
                    maxLength={60}
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Hero Headline</label>
                  <Input
                    value={siteForm.heroHeadline}
                    onChange={(e) => setSiteDraft({ ...siteForm, heroHeadline: e.target.value })}
                    maxLength={100}
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium text-muted-foreground">Subtitle</label>
                  <Input
                    value={siteForm.subtitle}
                    onChange={(e) => setSiteDraft({ ...siteForm, subtitle: e.target.value })}
                    maxLength={220}
                  />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <label className="block text-xs font-medium text-muted-foreground">Home Link Label</label>
                    <Input
                      value={siteForm.homeLabel}
                      onChange={(e) => setSiteDraft({ ...siteForm, homeLabel: e.target.value })}
                      placeholder="example.com"
                      maxLength={40}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="block text-xs font-medium text-muted-foreground">Home Link URL</label>
                    <Input
                      value={siteForm.homeUrl}
                      onChange={(e) => setSiteDraft({ ...siteForm, homeUrl: e.target.value })}
                      placeholder="https://example.com"
                    />
                  </div>
                </div>
                <div className="flex items-center justify-end gap-2 pt-1">
                  {isSiteDirty && savedSiteDraft && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setSiteDraft(savedSiteDraft)}
                      disabled={saveSiteMutation.isPending}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      Reset
                    </Button>
                  )}
                  <Button
                    size="sm"
                    disabled={saveSiteMutation.isPending || !isSiteDirty}
                    onClick={() => saveSiteMutation.mutate(siteForm)}
                  >
                    {saveSiteMutation.isPending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    Save Site Settings
                  </Button>
                </div>
              </CardContent>
            )}
          </Card>
        )}
      </div>
    </div>
  )
}
