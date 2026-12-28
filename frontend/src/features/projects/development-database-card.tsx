import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Database, ExternalLink, KeyRound, Play, Plus, RefreshCw, ShieldAlert, Square, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useCurrentUser, usePermission } from '@/components/auth/permission-guard'
import { Skeleton } from '@/components/ui/feedback'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { workspaceApi } from '@/api/workspace-client'
import type { Project } from '@/types/domain'
import type { DevelopmentDatabase, DevelopmentDatabaseArchive, DevelopmentEngine, WorkspaceCommandResult } from '@/types/workspace'
import { formatBytes } from '@/lib/utils'

const labels: Record<DevelopmentEngine, string> = { postgres: 'PostgreSQL', mysql: 'MySQL', mongodb: 'MongoDB' }
const tools: Record<DevelopmentEngine, string> = { postgres: 'pgAdmin', mysql: 'phpMyAdmin', mongodb: 'Mongo Express' }
const field = 'w-full rounded-md border border-border bg-background px-3 py-2 text-sm'

type Confirmation = { engine: DevelopmentEngine; archive?: DevelopmentDatabaseArchive }

function DatabaseCard({ project, database, running, canManage, eligible, busy, perform, confirm }: {
  project: string;database: DevelopmentDatabase & {engine: DevelopmentEngine};running: boolean;canManage: boolean;eligible: boolean;busy: boolean;
  perform: (task: () => Promise<unknown>) => Promise<void>;confirm: (value: Confirmation) => void
}) {
  const engine=database.engine
  const active=database.state==='running' && running
  const [credentials,setCredentials]=useState<Awaited<ReturnType<typeof workspaceApi.databaseCredentials>> | null>(null)
  const [sql,setSql]=useState('SELECT 1;')
  const [operation,setOperation]=useState('collections')
  const [collection,setCollection]=useState('')
  const [filter,setFilter]=useState('{}')
  const [document,setDocument]=useState('{}')
  const [result,setResult]=useState<WorkspaceCommandResult | null>(null)
  const [consoleUrl,setConsoleUrl]=useState<string | null>(null)
  function query() {
    setResult(null)
    void perform(async()=>{
      const input=engine==='mongodb'?{engine,operation,collection,filter:JSON.parse(filter),document:JSON.parse(document)}:{engine,query:sql}
      setResult(await workspaceApi.queryDatabase(project,input))
    })
  }
  return <Card>
    <CardHeader className="flex-wrap">
      <CardTitle className="flex items-center gap-2"><Database className="h-4 w-4 text-primary" /> {labels[engine]}</CardTitle>
      <Badge variant={active?'healthy':'outline'}>{active?'Running':'Stopped'}</Badge>
    </CardHeader>
    <CardContent className="space-y-4">
      {!eligible && <p className="text-xs text-status-warning">Legacy development engine. This engine is no longer registered for the production project.</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy||!active} onClick={()=>void perform(async()=>{await workspaceApi.openDatabaseConsole(project,engine);const ticket=await workspaceApi.databaseConsoleTicket(project,engine);setConsoleUrl(ticket.url)})}><ExternalLink className="h-4 w-4" /> Open {tools[engine]}</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={()=>credentials?setCredentials(null):void perform(async()=>setCredentials(await workspaceApi.databaseCredentials(project,engine)))}><KeyRound className="h-4 w-4" /> {credentials?'Hide Credentials':'Credentials'}</Button>
        {canManage && <>
          <Button size="sm" variant="outline" disabled={busy} onClick={()=>void perform(()=>workspaceApi.enableDatabase(project,engine,running?!active:!database.enabled))}>{(running?active:database.enabled)?<><Square className="h-3.5 w-3.5" /> Stop DB</>:<><Play className="h-3.5 w-3.5" /> Start DB</>}</Button>
          <Button size="sm" variant="destructive" disabled={busy} onClick={()=>confirm({engine})}><Trash2 className="h-3.5 w-3.5" /> Archive & Delete</Button>
        </>}
      </div>
      {consoleUrl && <div className="rounded-md border border-border bg-background p-3 text-sm flex flex-wrap items-center justify-between gap-2"><span>Console access is ready. The one-use link expires in 90 seconds.</span><Button size="sm" asChild><a href={consoleUrl} target="_blank" rel="noopener noreferrer" onClick={()=>setTimeout(()=>setConsoleUrl(null),0)}>Launch {tools[engine]} <ExternalLink className="h-3.5 w-3.5" /></a></Button></div>}
      <div className="text-xs font-mono text-muted-foreground">Workspace connection · {database.host}:{database.port} / {database.database}</div>
      {credentials && <div className="space-y-2 rounded-md border border-border bg-background p-3 text-xs"><p>Development credentials (workspace only)</p>{(['username','password'] as const).map(key=><div key={key} className="flex items-center justify-between gap-2"><span>{key}</span><code className="min-w-0 break-all">{credentials[key]}</code><Button variant="outline" size="sm" onClick={()=>void navigator.clipboard.writeText(credentials[key])}>Copy</Button></div>)}</div>}
      {active && <details className="rounded-md border border-border p-3"><summary className="cursor-pointer text-sm font-medium">Query console</summary><div className="mt-3 space-y-3">
        {engine==='mongodb'?<>
          <label className="block text-xs text-muted-foreground">Operation<select className={field} value={operation} onChange={e=>setOperation(e.target.value)}>{['collections','find','insert','update','delete'].map(value=><option key={value}>{value}</option>)}</select></label>
          {operation!=='collections'&&<label className="block text-xs text-muted-foreground">Collection<input className={field} value={collection} onChange={e=>setCollection(e.target.value)} /></label>}
          {['find','update','delete'].includes(operation)&&<label className="block text-xs text-muted-foreground">Filter (JSON)<textarea className={`${field} font-mono`} value={filter} onChange={e=>setFilter(e.target.value)} /></label>}
          {['insert','update'].includes(operation)&&<label className="block text-xs text-muted-foreground">Document (JSON)<textarea className={`${field} font-mono`} value={document} onChange={e=>setDocument(e.target.value)} /></label>}
        </>:<label className="block text-xs text-muted-foreground">SQL statement<textarea className={`${field} min-h-24 font-mono`} value={sql} onChange={e=>setSql(e.target.value)} /></label>}
        <Button size="sm" disabled={busy} onClick={query}><Play className="h-3.5 w-3.5"/> Run Query</Button>
        {result&&<div><p className="text-xs text-muted-foreground">{result.exitCode===0?'Completed':'Query failed'}{result.truncated?' · Output truncated':''}</p><pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-md border border-border bg-background p-3 text-xs">{result.output||'(No output)'}</pre></div>}
      </div></details>}
    </CardContent>
  </Card>
}

export function ProjectDevelopmentDatabaseTab({project}:{project:Project}) {
  const user=useCurrentUser(),canManage=usePermission('projects:manage'),qc=useQueryClient()
  const queryKey=['project-workspace',project.id,user?.id]
  const query=useQuery({queryKey,queryFn:()=>workspaceApi.get(project.id),retry:false})
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[confirmation,setConfirmation]=useState<Confirmation|null>(null),[phrase,setPhrase]=useState(''),[password,setPassword]=useState('')
  async function perform(task:()=>Promise<unknown>){setBusy(true);setError('');try{await task();await qc.invalidateQueries({queryKey})}catch(e){setError(e instanceof Error?e.message:'Database operation failed')}finally{setBusy(false)}}
  function confirm(value:Confirmation){setPhrase('');setPassword('');setError('');setConfirmation(value)}
  function closeConfirmation(){if(busy)return;setConfirmation(null);setPhrase('');setPassword('');setError('')}
  if(query.isLoading)return <Skeleton className="h-52 w-full" />
  if(query.isError||!query.data)return <Card className="p-6 text-center space-y-3"><p className="font-semibold">Failed to load development databases</p><p className="text-sm text-muted-foreground">{query.error?.message}</p><Button size="sm" onClick={()=>void query.refetch()}>Retry</Button></Card>
  const workspace=query.data
  const workspaceLink=<Button size="sm" variant="outline" asChild><Link to={`/projects/${encodeURIComponent(project.name)}?tab=workspace`}>Open AI Workspace</Link></Button>
  if(!workspace.enabled||['provisioning','deleting'].includes(workspace.state))return <Card><CardHeader><CardTitle>Development Databases</CardTitle></CardHeader><CardContent className="space-y-3"><p className="text-sm text-muted-foreground">Create or finish configuring the workspace before adding optional development databases.</p>{workspaceLink}</CardContent></Card>
  const databases=(workspace.developmentDatabases??(workspace.developmentDatabase?.engine?[workspace.developmentDatabase]:[])).filter((db):db is DevelopmentDatabase&{engine:DevelopmentEngine}=>Boolean(db.engine))
  const allowed=workspace.availableDevelopmentEngines??[]
  const available=allowed.filter(engine=>!databases.some(db=>db.engine===engine))
  const running=workspace.state==='running'
  return <div className="space-y-4">
    <Card><CardHeader className="flex-wrap"><CardTitle>Development Databases</CardTitle><Button size="sm" variant="ghost" disabled={busy} onClick={()=>void query.refetch()}><RefreshCw className="h-4 w-4"/> Refresh</Button></CardHeader><CardContent className="space-y-3">
      <p className="text-sm text-muted-foreground">Optional isolated database engines matched to the project's registered databases. Use the browser management tool or connect from the development workspace.</p>
      {!running&&<div className="flex flex-wrap items-center gap-3"><p className="text-sm text-muted-foreground">Workspace stopped. Start it before opening a console.</p>{workspaceLink}</div>}
      {canManage&&available.length>0&&<div className="flex flex-wrap gap-2">{available.map(engine=><Button key={engine} size="sm" disabled={busy} onClick={()=>void perform(()=>workspaceApi.configureDatabase(project.id,engine))}><Plus className="h-4 w-4"/> Add {labels[engine]}</Button>)}</div>}
      {!databases.length&&<p className="text-sm text-muted-foreground">{allowed.length?(canManage?'Select a development engine when needed.':'Ask an administrator to enable a development database.'):'This project has no registered database engines.'}</p>}
      {busy&&<p className="text-sm text-muted-foreground">Database operation in progress…</p>}
      {error&&!confirmation&&<p role="alert" className="text-sm text-destructive">{error}</p>}
    </CardContent></Card>
    <div className="grid gap-4 grid-cols-1 xl:grid-cols-2">{databases.map(database=><DatabaseCard key={database.engine} project={project.id} database={database} eligible={allowed.includes(database.engine)} running={running} canManage={canManage} busy={busy} perform={perform} confirm={confirm}/>)}</div>
    {canManage&&<Card><CardHeader><CardTitle className="flex items-center gap-2"><Archive className="h-4 w-4"/> Deleted Development DBs</CardTitle></CardHeader><CardContent className="space-y-3">
      {(workspace.developmentDatabaseArchives??[]).length===0?<p className="text-sm text-muted-foreground">No recovery archives.</p>:(workspace.developmentDatabaseArchives??[]).map(archive=><div key={archive.archiveId} className="flex items-center justify-between gap-2 border-b border-border pb-2"><div><p className="text-sm">{labels[archive.engine]} · {formatBytes(archive.sizeBytes)}</p><p className="text-xs text-muted-foreground">{new Date(archive.created*1000).toLocaleString()}</p></div><Button size="sm" variant="outline" disabled={busy||!available.includes(archive.engine)} onClick={()=>confirm({engine:archive.engine,archive})}>Restore</Button></div>)}
    </CardContent></Card>}
    {confirmation && <Dialog open onOpenChange={open => { if (!open) closeConfirmation() }}>
      <DialogContent className="max-w-md" onEscapeKeyDown={event => { if (busy) event.preventDefault() }} onPointerDownOutside={event => { if (busy) event.preventDefault() }}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><ShieldAlert className={`h-4 w-4 ${confirmation.archive ? 'text-primary' : 'text-status-danger'}`} />{confirmation.archive ? 'Restore Development DB' : 'Archive & Delete Development DB'}</DialogTitle>
          <DialogDescription>{confirmation.archive ? 'Restore the verified development archive into the workspace.' : 'The workspace is stopped briefly to create and verify a recovery archive before removing the selected development database.'}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={event => {
          event.preventDefault()
          if (busy || phrase !== `${project.name}/${confirmation.engine}` || !password) return
          const action = confirmation
          const secret = password
          setPassword('')
          void perform(async () => {
            if (action.archive) await workspaceApi.restoreDatabase(project.id, action.engine, action.archive.archiveId, phrase, secret)
            else await workspaceApi.deleteDatabase(project.id, action.engine, phrase, secret)
            setConfirmation(null)
            setPhrase('')
          })
        }}>
          <div className="space-y-2 rounded-lg border border-border bg-surface p-3 text-xs">
            <div className="flex items-center justify-between gap-2"><span className="text-muted-foreground">Target resource</span><span className="font-mono break-all text-right">{project.name}/{confirmation.engine}</span></div>
            <div className="flex items-center justify-between gap-2"><span className="text-muted-foreground">Backup status</span><Badge variant={confirmation.archive ? 'healthy' : 'outline'}>{confirmation.archive ? 'Verified recovery archive' : 'Automatically created and verified'}</Badge></div>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="devdb-confirm-phrase" className="text-sm">Type <code className="font-mono font-medium">{project.name}/{confirmation.engine}</code> to confirm</label>
            <Input id="devdb-confirm-phrase" value={phrase} onChange={event => setPhrase(event.target.value)} disabled={busy} autoComplete="off" />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="devdb-confirm-password" className="text-sm">Administrator password</label>
            <Input id="devdb-confirm-password" type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} disabled={busy} />
          </div>
          {error && <p role="alert" className="text-sm text-status-danger">{error}</p>}
          {busy && <p role="status" className="text-sm text-muted-foreground">Database operation in progress…</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={closeConfirmation}>Cancel</Button>
            <Button type="submit" variant={confirmation.archive ? 'default' : 'destructive'} disabled={busy || phrase !== `${project.name}/${confirmation.engine}` || !password}>{confirmation.archive ? 'Restore Database' : 'Archive & Delete'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>}
  </div>
}
