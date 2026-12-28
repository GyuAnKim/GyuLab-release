import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FileUp, KeyRound, Loader2, Package, ShieldCheck, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { toast } from 'sonner'
import { resourcesApi } from '@/api/resources-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { formatBytes, formatRelativeTime } from '@/lib/utils'
import type { Project } from '@/types/domain'
import type { ProjectExportRecord } from '@/types/profiles'

export function ProjectTransferCard({ project }: { project: Project }) {
  const qc = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [includeDbBackup, setIncludeDbBackup] = useState(false)
  const [importTarget, setImportTarget] = useState<ProjectExportRecord | null>(null)

  const { data: exportsList = [] } = useQuery({
    queryKey: ['project-exports', project.name],
    queryFn: () => resourcesApi.listProjectExports(project.name),
  })

  const exportMutation = useMutation({
    mutationFn: () => resourcesApi.exportProject(project.name, includeDbBackup),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['project-exports', project.name] })
      toast.success(res.message)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const uploadMutation = useMutation({
    mutationFn: (file: File) => resourcesApi.uploadProjectExport(file),
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['project-exports', project.name] })
      toast.success(res.message)
      setImportTarget(res)
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Card>
      <CardHeader className="flex-wrap">
        <CardTitle className="flex items-center gap-2">
          <Package className="h-4 w-4 text-primary" />
          Project Export / Import (Server Migration)
        </CardTitle>
        <Badge variant="healthy">
          <ShieldCheck className="h-3 w-3" />
          Secrets Excluded by Default
        </Badge>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface p-3.5">
          <div className="space-y-1.5">
            <p className="text-xs text-muted-foreground">
              Packages source code, Dockerfile, Deployment Profiles, env templates, migration manifests, and SHA-256 checksums. SSH keys &amp; secret passwords are never exported.
            </p>
            <label className="flex items-center gap-2 text-xs text-foreground cursor-pointer">
              <input type="checkbox" checked={includeDbBackup} onChange={(e) => setIncludeDbBackup(e.target.checked)} />
              Include latest verified database backup(s)
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".tar.gz,.tgz,application/gzip"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) uploadMutation.mutate(file)
                e.target.value = ''
              }}
            />
            <Button
              size="sm"
              variant="outline"
              disabled={uploadMutation.isPending}
              onClick={() => fileInputRef.current?.click()}
            >
              {uploadMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileUp className="h-3.5 w-3.5" />}
              Upload Bundle
            </Button>
            <Button size="sm" disabled={exportMutation.isPending} onClick={() => exportMutation.mutate()}>
              {exportMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              Export Bundle
            </Button>
          </div>
        </div>

        {exportsList.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-medium text-muted-foreground">Export &amp; Uploaded Bundles</p>
            {exportsList.map((exp) => (
              <div key={exp.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3.5 py-2.5 text-xs">
                <div className="space-y-0.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-medium text-foreground">{exp.id}</span>
                    {exp.projectId === 'uploaded' && <Badge variant="info">Uploaded · {exp.projectName}</Badge>}
                    <Badge variant="outline">{formatBytes(exp.sizeBytes)}</Badge>
                    {exp.includeDbBackup && <Badge variant="info">With DB Backup</Badge>}
                  </div>
                  <p className="font-mono text-[11px] text-muted-foreground truncate">
                    sha256:{exp.sha256.slice(0, 16)} · {exp.manifest.fileCount ?? 0} files · {formatRelativeTime(exp.createdAt)}
                  </p>
                </div>
                <div className="flex items-center gap-1.5">
                  <a
                    href={resourcesApi.exportDownloadUrl(exp.id)}
                    download
                    className={`inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted ${!exp.available ? 'pointer-events-none opacity-50' : ''}`}
                  >
                    <Download className="h-3.5 w-3.5" />
                    .tar.gz
                  </a>
                  <Button size="sm" variant="outline" disabled={!exp.available} onClick={() => setImportTarget(exp)}>
                    <Upload className="h-3.5 w-3.5" />
                    Import / Clone
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}

        {importTarget && (
          <ImportDialog
            record={importTarget}
            onClose={() => setImportTarget(null)}
            onImported={() => {
              void qc.invalidateQueries({ queryKey: ['projects'] })
              void qc.invalidateQueries({ queryKey: ['overview'] })
            }}
          />
        )}
      </CardContent>
    </Card>
  )
}

interface EnvEntryState {
  profileName: string
  key: string
  secret: boolean
  value: string
}

function ImportDialog({
  record,
  onClose,
  onImported,
}: {
  record: ProjectExportRecord
  onClose: () => void
  onImported: () => void
}) {
  const [targetName, setTargetName] = useState(`${record.projectName}-copy`)
  const [createProfiles, setCreateProfiles] = useState(true)
  const [customEngines, setCustomEngines] = useState<string[] | null>(null)
  const [restoreDbOverride, setRestoreDbOverride] = useState<boolean | null>(null)
  const [envOverrides, setEnvOverrides] = useState<Record<string, string>>({})

  const { data: inspected, isLoading: inspecting } = useQuery({
    queryKey: ['project-export-inspect', record.id],
    queryFn: () => resourcesApi.inspectProjectExport(record.id),
  })

  const includedDbEngines = (inspected?.manifest.includedDatabases ?? record.manifest.includedDatabases ?? []).map(
    (d) => d.engine,
  )
  const engines = customEngines ?? includedDbEngines
  const restoreDbBackup = restoreDbOverride ?? includedDbEngines.length > 0

  const envEntries: EnvEntryState[] = []
  for (const [profileName, vars] of Object.entries(inspected?.envTemplate ?? {})) {
    for (const v of vars) {
      const k = `${profileName}::${v.key}`
      envEntries.push({
        profileName,
        key: v.key,
        secret: v.secret,
        value: k in envOverrides ? envOverrides[k] : (v.value || ''),
      })
    }
  }

  const toggleEngine = (eng: string) => {
    const next = engines.includes(eng) ? engines.filter((e) => e !== eng) : [...engines, eng]
    setCustomEngines(next)
  }

  const updateEnvValue = (profileName: string, key: string, value: string) =>
    setEnvOverrides((prev) => ({ ...prev, [`${profileName}::${key}`]: value }))

  const importMutation = useMutation({
    mutationFn: () => {
      const envVars: Record<string, { value: string; secret: boolean; profileName?: string }> = {}
      for (const entry of envEntries) {
        if (entry.value.trim() !== '') {
          envVars[entry.key] = {
            value: entry.value,
            secret: entry.secret,
            profileName: entry.profileName,
          }
        }
      }
      return resourcesApi.importProjectExport(record.id, {
        targetProjectName: targetName.trim().toLowerCase(),
        databaseEngines: engines,
        restoreDbBackup: includedDbEngines.length > 0 && restoreDbBackup,
        envVars,
        createProfiles,
      })
    },
    onSuccess: (res) => {
      onImported()
      toast.success(res.message)
      onClose()
    },
    onError: (e: Error) => toast.error(e.message),
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-lg max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Import Project Bundle</DialogTitle>
          <DialogDescription>
            Verifies SHA-256 integrity, restores source &amp; Docker config, provisions &amp; restores databases, re-applies environment variables, and recreates portable Deployment Profiles.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <label className="block space-y-1 text-xs font-medium text-muted-foreground">
            <span>New project name</span>
            <Input className="font-mono" value={targetName} onChange={(e) => setTargetName(e.target.value)} />
          </label>

          <div className="space-y-1.5">
            <p className="text-xs font-medium text-muted-foreground">Provision databases</p>
            <div className="flex flex-wrap gap-3">
              {(['postgres', 'mysql', 'mongodb'] as const).map((eng) => {
                const hasBackup = includedDbEngines.includes(eng)
                return (
                  <label key={eng} className="flex items-center gap-1.5 text-xs text-foreground cursor-pointer">
                    <input type="checkbox" checked={engines.includes(eng)} onChange={() => toggleEngine(eng)} />
                    <span>{eng}</span>
                    {hasBackup && <Badge variant="info" className="text-[10px]">backup in bundle</Badge>}
                  </label>
                )
              })}
            </div>
            {includedDbEngines.length > 0 && (
              <label className="flex items-center gap-2 pt-1 text-xs text-foreground cursor-pointer">
                <input
                  type="checkbox"
                  checked={restoreDbBackup}
                  onChange={(e) => setRestoreDbOverride(e.target.checked)}
                />
                Restore database backup data from bundle into selected databases
              </label>
            )}
          </div>

          <label className="flex items-center gap-2 text-xs text-foreground cursor-pointer">
            <input type="checkbox" checked={createProfiles} onChange={(e) => setCreateProfiles(e.target.checked)} />
            Recreate Deployment Profiles from export bundle
          </label>

          {inspecting ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Inspecting bundle manifest &amp; environment template...
            </div>
          ) : envEntries.length > 0 ? (
            <div className="space-y-2 rounded-lg border border-border bg-surface p-3">
              <div className="flex items-center justify-between">
                <p className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                  <KeyRound className="h-3.5 w-3.5 text-primary" />
                  Reconfigure Environment Variables
                </p>
                <span className="text-[11px] text-muted-foreground">Secrets were omitted on export</span>
              </div>
              <div className="space-y-2 max-h-48 overflow-y-auto pr-1">
                {envEntries.map((entry) => (
                  <div key={`${entry.profileName}-${entry.key}`} className="grid grid-cols-1 gap-1 sm:grid-cols-5 sm:items-center">
                    <div className="sm:col-span-2 min-w-0">
                      <p className="font-mono text-[11px] font-medium text-foreground truncate">{entry.key}</p>
                      <p className="text-[10px] text-muted-foreground truncate">
                        {entry.profileName} {entry.secret ? '· secret' : '· plain'}
                      </p>
                    </div>
                    <Input
                      className="sm:col-span-3 h-8 font-mono text-xs"
                      type={entry.secret ? 'password' : 'text'}
                      placeholder={entry.secret ? 'Enter new secret value (optional)' : 'Value'}
                      value={entry.value}
                      onChange={(e) => updateEnvValue(entry.profileName, entry.key, e.target.value)}
                    />
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={importMutation.isPending}>Cancel</Button>
          <Button onClick={() => importMutation.mutate()} disabled={!targetName.trim() || importMutation.isPending}>
            {importMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Verify &amp; Import
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
