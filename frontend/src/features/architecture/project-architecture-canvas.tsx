import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Box, Cloud, Database, Globe, Lock, Network, Shield, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { StatusIndicator } from '@/components/ui/status-indicator'
import { cn } from '@/lib/utils'
import type { Project, ServiceHealth } from '@/types/domain'

interface InfraNodeData extends Record<string, unknown> {
  kind: 'external' | 'proxy' | 'network' | 'app' | 'database'
  roleLabel: string
  title: string
  subtitle: string
  meta?: string
  health: ServiceHealth
  details: { label: string; value: string }[]
  attached?: boolean
  isPublic?: boolean
}

const NODE_W = 236
const NODE_H = 98
const DB_STEP = 118

function InfraNode({ data, selected }: NodeProps<Node<InfraNodeData>>) {
  const accent = (() => {
    switch (data.kind) {
      case 'external':
        return data.isPublic
          ? { box: 'border-amber-500/30 bg-amber-500/10 text-amber-400', ring: 'border-amber-500/40', icon: <Cloud className="h-3.5 w-3.5" /> }
          : { box: 'border-indigo-500/30 bg-indigo-500/10 text-indigo-400', ring: 'border-indigo-500/40', icon: <Lock className="h-3.5 w-3.5" /> }
      case 'proxy':
        return { box: 'border-sky-500/30 bg-sky-500/10 text-sky-400', ring: 'border-sky-500/40', icon: <Shield className="h-3.5 w-3.5" /> }
      case 'app':
        return { box: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400', ring: 'border-emerald-500/40', icon: <Box className="h-3.5 w-3.5" /> }
      case 'database':
        return data.attached === false
          ? { box: 'border-amber-500/30 bg-amber-500/10 text-amber-400', ring: 'border-amber-500/40', icon: <Database className="h-3.5 w-3.5" /> }
          : { box: 'border-blue-500/30 bg-blue-500/10 text-blue-400', ring: 'border-blue-500/40', icon: <Database className="h-3.5 w-3.5" /> }
      default:
        return { box: 'border-border bg-secondary text-muted-foreground', ring: 'border-border-strong', icon: <Globe className="h-3.5 w-3.5" /> }
    }
  })()

  return (
    <div
      style={{ width: NODE_W }}
      className={cn(
        'rounded-xl border bg-card/95 px-3.5 py-3 text-card-foreground shadow-md backdrop-blur-sm transition-all cursor-pointer',
        selected ? 'border-primary ring-2 ring-primary/30 shadow-lg' : 'border-border-strong hover:border-primary/50',
        data.kind === 'database' && data.attached === false && 'border-dashed border-status-warning/60 opacity-90',
      )}
    >
      <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !bg-border-strong !border-2 !border-background" />

      <div className="flex items-start gap-2.5 min-w-0">
        <div className={cn('flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border', accent.box)}>
          {accent.icon}
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[9.5px] font-semibold uppercase tracking-wider text-muted-foreground leading-none">
            {data.roleLabel}
          </p>
          <p className="mt-1 font-mono text-xs font-semibold text-foreground truncate" title={data.title}>
            {data.title}
          </p>
          <p className="text-[11px] text-muted-foreground truncate" title={data.subtitle}>
            {data.subtitle}
          </p>
        </div>
      </div>

      <div className="mt-2.5 pt-2 border-t border-border/80 flex items-center justify-between gap-2">
        <StatusIndicator status={data.health} />
        {data.meta && (
          <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground border border-border/70">
            {data.meta}
          </span>
        )}
      </div>

      <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !bg-border-strong !border-2 !border-background" />
    </div>
  )
}

function NetworkBoundaryNode({ data }: NodeProps<Node<{ label: string; subtitle: string }>>) {
  return (
    <div className="h-full w-full rounded-2xl border border-dashed border-primary/35 bg-primary/[0.035] p-3.5 pointer-events-none">
      <div className="flex items-center justify-between gap-3">
        <span className="inline-flex items-center gap-1.5 rounded-md bg-background/95 border border-border px-2.5 py-1 font-mono text-[11px] font-medium text-primary shadow-2xs">
          <Network className="h-3.5 w-3.5" />
          {data.label}
        </span>
        <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          {data.subtitle}
        </span>
      </div>
    </div>
  )
}

const nodeTypes = {
  infra: InfraNode,
  boundary: NetworkBoundaryNode,
}

const EDGE_LABEL_BG = {
  fill: '#111115',
  stroke: '#27272a',
  strokeWidth: 1,
}

export function ProjectArchitectureCanvas({ project }: { project: Project }) {
  const [selectedNode, setSelectedNode] = useState<InfraNodeData | null>(null)

  const initialGraph = useMemo(() => {
    const activeDbs = project.databases.filter((db) => db.status !== 'deleted')
    const dbCount = activeDbs.length

    const dbStackHeight = dbCount > 0 ? (dbCount - 1) * DB_STEP + NODE_H : NODE_H
    const boundaryTop = 28
    const boundaryHeaderSpace = 58
    const boundaryBottomPad = 32
    const boundaryHeight = Math.max(220, boundaryHeaderSpace + dbStackHeight + boundaryBottomPad)

    const col1X = 32
    const col2X = col1X + NODE_W + 116
    const boundaryX = col2X + NODE_W + 84
    const col3X = boundaryX + 32
    const col4X = col3X + NODE_W + 124
    const boundaryWidth = dbCount > 0 ? col4X + NODE_W + 32 - boundaryX : col3X + NODE_W + 32 - boundaryX

    const centerY = boundaryTop + boundaryHeaderSpace + Math.max(0, (dbStackHeight - NODE_H) / 2)

    const isPublic = project.visibility === 'public'
    const providerName =
      project.publicExposure?.provider === 'cloudflare-tunnel'
        ? 'Cloudflare Tunnel'
        : project.publicExposure?.provider === 'tailscale-funnel'
          ? 'Tailscale Funnel'
          : 'Tailscale Mesh'
    const ingressSubtitle = isPublic
      ? project.publicExposure?.accessMode === 'invite_only'
        ? 'Invite-Only gateway'
        : 'Public HTTPS ingress'
      : 'Private mesh access'

    const nodes: Node[] = [
      {
        id: 'boundary-private',
        type: 'boundary',
        position: { x: boundaryX, y: boundaryTop },
        draggable: false,
        selectable: false,
        style: { width: boundaryWidth, height: boundaryHeight, zIndex: 0 },
        data: {
          label: project.networkName,
          subtitle: 'Isolated Docker Bridge',
        },
      },
      {
        id: 'node-external',
        type: 'infra',
        position: { x: col1X, y: centerY },
        data: {
          kind: 'external',
          roleLabel: 'Ingress',
          title: providerName,
          subtitle: ingressSubtitle,
          meta: 'HTTPS :443',
          health: 'healthy',
          isPublic,
          details: [
            { label: 'Internal Domain', value: project.domain },
            ...(project.publicExposure?.publicUrl
              ? [{ label: 'Public URL', value: project.publicExposure.publicUrl }]
              : []),
            { label: 'Access', value: isPublic ? (project.publicExposure?.accessMode === 'invite_only' ? 'Invite-Only' : 'Public') : 'Private (Tailscale)' },
            { label: 'DNS', value: 'BIND9 authoritative' },
          ],
        } satisfies InfraNodeData,
      },
      {
        id: 'node-nginx',
        type: 'infra',
        position: { x: col2X, y: centerY },
        data: {
          kind: 'proxy',
          roleLabel: 'Reverse Proxy',
          title: 'Nginx TLS Proxy',
          subtitle: 'Private CA · TLS termination',
          meta: project.httpsEnabled ? 'TLSv1.3' : 'HTTP',
          health: 'healthy',
          details: [
            { label: 'Virtual Host', value: project.domain },
            { label: 'Upstream', value: `${project.containerName}:${project.internalPort}` },
            { label: 'TLS', value: project.httpsEnabled ? 'Active (TLSv1.3)' : 'Disabled' },
          ],
        } satisfies InfraNodeData,
      },
      {
        id: 'node-app',
        type: 'infra',
        position: { x: col3X, y: centerY },
        data: {
          kind: 'app',
          roleLabel: 'Application Container',
          title: project.name,
          subtitle: `${project.framework} · ${project.runtime}`,
          meta: `:${project.internalPort}`,
          health: project.status === 'running' ? 'healthy' : project.status === 'degraded' ? 'degraded' : 'down',
          details: [
            { label: 'Container', value: project.containerName },
            { label: 'Image', value: project.imageTag || '—' },
            { label: 'Branch', value: project.gitBranch ? `${project.gitBranch}${project.gitCommit ? ` (${project.gitCommit})` : ''}` : '—' },
            { label: 'CPU / RAM', value: `${project.cpuPercent.toFixed(1)}% · ${project.memoryMb} / ${project.memoryLimitMb} MB` },
          ],
        } satisfies InfraNodeData,
      },
    ]

    const edges: Edge[] = [
      {
        id: 'edge-ext-nginx',
        source: 'node-external',
        target: 'node-nginx',
        type: 'smoothstep',
        className: 'edge-animated-flow',
        style: { stroke: isPublic ? '#f59e0b' : '#6366f1', strokeWidth: 1.75 },
        label: 'HTTPS',
        labelStyle: { fontSize: 10, fill: '#d4d4d8', fontFamily: 'JetBrains Mono', fontWeight: 500 },
        labelBgStyle: EDGE_LABEL_BG,
        labelBgPadding: [7, 3],
        labelBgBorderRadius: 6,
      },
      {
        id: 'edge-nginx-app',
        source: 'node-nginx',
        target: 'node-app',
        type: 'smoothstep',
        className: project.status === 'running' ? 'edge-animated-flow' : undefined,
        style: { stroke: project.status === 'running' ? '#22c55e' : '#71717a', strokeWidth: 1.75 },
        label: `HTTP :${project.internalPort}`,
        labelStyle: { fontSize: 10, fill: '#d4d4d8', fontFamily: 'JetBrains Mono', fontWeight: 500 },
        labelBgStyle: EDGE_LABEL_BG,
        labelBgPadding: [7, 3],
        labelBgBorderRadius: 6,
      },
    ]

    activeDbs.forEach((db, idx) => {
      const y = boundaryTop + boundaryHeaderSpace + idx * DB_STEP
      const engineLabel =
        db.engine === 'postgres' ? 'PostgreSQL' : db.engine === 'mysql' ? 'MySQL' : 'MongoDB'
      nodes.push({
        id: `node-db-${db.id}`,
        type: 'infra',
        position: { x: col4X, y },
        data: {
          kind: 'database',
          roleLabel: `${engineLabel} ${db.version}`,
          title: db.databaseName,
          subtitle: db.attached ? 'Attached bridge' : 'Detached (offline)',
          meta: `:${db.port}`,
          health: db.attached ? db.connectionHealth : 'degraded',
          attached: db.attached,
          details: [
            { label: 'Engine', value: `${engineLabel} ${db.version}` },
            { label: 'Database', value: db.databaseName },
            { label: 'Bridge', value: db.networkName },
            { label: 'Env Prefix', value: `${db.envPrefix}*` },
            { label: 'Sessions / Size', value: `${db.activeSessions} · ${db.sizeMb} MB` },
            { label: 'Backup', value: db.backupVerified ? 'Verified' : 'None yet' },
          ],
        } satisfies InfraNodeData,
      })

      edges.push({
        id: `edge-app-db-${db.id}`,
        source: 'node-app',
        target: `node-db-${db.id}`,
        type: 'smoothstep',
        className: db.attached ? 'edge-animated-flow' : undefined,
        style: {
          stroke: db.attached ? '#3b82f6' : '#f59e0b',
          strokeWidth: 1.75,
          strokeDasharray: db.attached ? undefined : '5 5',
        },
        label: db.attached ? 'attached' : 'detached',
        labelStyle: {
          fontSize: 10,
          fill: db.attached ? '#93c5fd' : '#fcd34d',
          fontFamily: 'JetBrains Mono',
          fontWeight: 500,
        },
        labelBgStyle: EDGE_LABEL_BG,
        labelBgPadding: [7, 3],
        labelBgBorderRadius: 6,
      })
    })

    return { nodes, edges }
  }, [project])

  const [nodes, setNodes, onNodesChange] = useNodesState(initialGraph.nodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState(initialGraph.edges)

  useEffect(() => {
    setNodes(initialGraph.nodes)
    setEdges(initialGraph.edges)
  }, [initialGraph, setNodes, setEdges])

  return (
    <div className="relative h-[460px] w-full overflow-hidden rounded-xl border border-border bg-[#09090d]">
      <div className="absolute left-3.5 top-3.5 z-10 flex items-center gap-2 pointer-events-none">
        <Badge variant="outline" className="bg-background/90 backdrop-blur-sm font-mono text-[10px]">
          Live Topology · Click node to inspect
        </Badge>
      </div>

      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodeClick={(_, node) => {
          if (node.type === 'infra') {
            setSelectedNode(node.data as InfraNodeData)
          }
        }}
        onPaneClick={() => setSelectedNode(null)}
        fitView
        fitViewOptions={{ padding: 0.18 }}
        minZoom={0.45}
        maxZoom={1.5}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="rgba(255,255,255,0.08)" />
        <Controls showInteractive={false} />
      </ReactFlow>

      {selectedNode && (
        <aside className="absolute right-3.5 top-3.5 z-20 w-76 rounded-xl border border-border-strong bg-popover/95 p-4 shadow-2xl backdrop-blur-md space-y-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {selectedNode.roleLabel}
              </p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-foreground truncate" title={selectedNode.title}>
                {selectedNode.title}
              </p>
              <p className="text-[11px] text-muted-foreground">{selectedNode.subtitle}</p>
            </div>
            <Button
              variant="ghost"
              size="icon-sm"
              className="h-6 w-6 shrink-0"
              onClick={() => setSelectedNode(null)}
              aria-label="Close inspector"
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>

          <StatusIndicator status={selectedNode.health} />

          <div className="space-y-2 border-t border-border pt-2.5 text-xs">
            {selectedNode.details.map((item) => (
              <div key={item.label} className="flex items-center justify-between gap-3">
                <span className="text-muted-foreground shrink-0">{item.label}</span>
                <span className="font-mono text-[11px] text-foreground truncate text-right" title={item.value}>
                  {item.value}
                </span>
              </div>
            ))}
          </div>
        </aside>
      )}
    </div>
  )
}
