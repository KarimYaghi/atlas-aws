/**
 * Overlay-dependent styling (spec Section 4). Network overlay shows structural
 * edges only. Exposure overlay dims everything except exposed resources and
 * their path from a pinned internet node. Path-check mode highlights the
 * evaluated endpoints by verdict.
 */

import type { Edge as RfEdge, Node as RfNode } from '@xyflow/react'
import { MarkerType } from '@xyflow/react'

import type { ExposureReport, ReachabilityVerdict } from '../../api/types'
import type { RfNodeData } from './graph'

const c = (token: string) => `var(--color-${token})`

export type Overlay = 'network' | 'exposure'

export interface OverlayInput {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
  overlay: Overlay
  exposure?: ExposureReport
  verdict?: ReachabilityVerdict | null
  reducedMotion: boolean
}

export function applyOverlay(input: OverlayInput): { nodes: RfNode<RfNodeData>[]; edges: RfEdge[] } {
  return input.overlay === 'exposure' ? exposureOverlay(input) : networkOverlay(input)
}

function styleStructuralEdges(edges: RfEdge[]): RfEdge[] {
  return edges.map((e) => {
    const kind = (e.data as { kind?: string } | undefined)?.kind
    const label = (e.data as { label?: string } | undefined)?.label
    if (kind === 'peering') {
      return {
        ...e,
        style: { stroke: c('line'), strokeDasharray: '5 5' },
        label: 'peered',
        labelStyle: { fill: c('lo'), fontSize: 10 },
      }
    }
    if (kind === 'gateway') {
      // TGW / VPN cross-VPC connectivity — structural infrastructure links.
      // Solid gold-neutral with the TGW/VPN label so the hub-and-spoke reads
      // clearly, distinct from traffic (near-white) and permission (dashed teal).
      return {
        ...e,
        type: 'smoothstep',
        pathOptions: { borderRadius: 14 },
        label,
        labelStyle: { fill: c('warn'), fontSize: 10, fontWeight: 600 },
        labelBgStyle: { fill: c('ink-1'), fillOpacity: 0.92 },
        labelBgPadding: [4, 2] as [number, number],
        labelBgBorderRadius: 3,
        markerEnd: { type: MarkerType.ArrowClosed, color: c('warn') },
        style: { stroke: c('warn'), strokeWidth: 1.75 },
      }
    }
    if (kind === 'access') {
      // IAM CAN_ACCESS: a principal can reach this resource by policy. Dashed
      // accent so it reads as a *permission* relationship, distinct from the
      // solid near-white network-connectivity lines.
      return {
        ...e,
        type: 'smoothstep',
        pathOptions: { borderRadius: 12 },
        style: { stroke: c('accent'), strokeWidth: 1.25, strokeDasharray: '4 4', opacity: 0.8 },
        markerEnd: { type: MarkerType.ArrowClosed, color: c('accent') },
      }
    }
    if (kind === 'security') {
      // the primary "who can talk to whom" lines — brighter than LB plumbing,
      // with the port called out on a chip so the diagram reads at a glance.
      // Near-white, not the teal accent: teal is reserved for selection and
      // would be ambiguous next to a selected node's ring (spec 4.1).
      // smoothstep routes cleanly around the AZ/subnet frames instead of the
      // long bezier loops the default edge draws across the grouped canvas.
      return {
        ...e,
        type: 'smoothstep',
        pathOptions: { borderRadius: 12 },
        label,
        labelStyle: { fill: c('hi'), fontSize: 10, fontWeight: 500 },
        labelBgStyle: { fill: c('ink-1'), fillOpacity: 0.92 },
        labelBgPadding: [4, 2] as [number, number],
        labelBgBorderRadius: 3,
        markerEnd: { type: MarkerType.ArrowClosed, color: c('hi') },
        style: { stroke: c('hi'), strokeWidth: 1.5 },
      }
    }
    return {
      ...e,
      label,
      labelStyle: { fill: c('lo'), fontSize: 10 },
      markerEnd: { type: MarkerType.ArrowClosed, color: c('lo') },
      style: { stroke: c('lo'), strokeWidth: 1.5 },
    }
  })
}

function networkOverlay(input: OverlayInput): {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
} {
  const nodes = input.nodes.map((n) => ({ ...n, data: { ...n.data, dim: false, highlight: undefined } }))
  const edges = styleStructuralEdges(input.edges)
  if (!input.verdict) return { nodes, edges }
  return applyPathCheck({ ...input, nodes, edges })
}

function exposureOverlay(input: OverlayInput): {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
} {
  const exposed = new Map((input.exposure?.resources ?? []).map((r) => [r.node_id, r]))
  const onCanvas = new Set(input.nodes.map((n) => n.id))

  const nodes: RfNode<RfNodeData>[] = input.nodes.map((n) => {
    const hit = exposed.get(n.id)
    return {
      ...n,
      data: {
        ...n.data,
        dim: !hit,
        highlight: hit ? 'exposed' : undefined,
        portBadge: hit ? portLabel(hit) : undefined,
      },
    }
  })

  // pinned internet node, top-left
  const minY = Math.min(0, ...input.nodes.map((n) => n.position.y))
  nodes.push({
    id: 'internet',
    type: 'internet',
    position: { x: -300, y: minY },
    data: { kind: 'internet', label: 'internet 0.0.0.0/0' },
    draggable: false,
    selectable: false,
  })

  const edges: RfEdge[] = input.edges.map((e) => ({
    ...e,
    style: { stroke: c('line'), opacity: 0.35 },
  }))
  for (const r of input.exposure?.resources ?? []) {
    if (!onCanvas.has(r.node_id)) continue
    edges.push({
      id: `exp:${r.node_id}`,
      source: 'internet',
      target: r.node_id,
      label: portLabel(r),
      labelStyle: { fill: c('danger'), fontSize: 10 },
      markerEnd: { type: MarkerType.ArrowClosed, color: c('danger') },
      style: { stroke: c('danger'), strokeWidth: 2 },
      animated: !input.reducedMotion,
    })
  }
  return { nodes, edges }
}

function applyPathCheck(input: OverlayInput): {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
} {
  const v = input.verdict!
  const tone = v.verdict === 'reachable' ? 'pass' : v.verdict === 'blocked' ? 'block' : 'unknown'
  const color = tone === 'pass' ? c('ok') : tone === 'block' ? c('danger') : c('lo')
  const nodes = input.nodes.map((n) => {
    if (n.id === v.source.id) return { ...n, data: { ...n.data, highlight: 'pass' as const } }
    if (n.id === v.destination.id) return { ...n, data: { ...n.data, highlight: tone } }
    return n
  })
  const edges: RfEdge[] = [
    ...input.edges,
    {
      id: 'pathcheck',
      source: v.source.id,
      target: v.destination.id,
      style: { stroke: color, strokeWidth: 2.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color },
      animated: !input.reducedMotion,
      zIndex: 10,
    },
  ]
  return { nodes, edges }
}

function portLabel(r: { open_ports: { from_port: number | null; to_port: number | null }[] }): string {
  const parts = r.open_ports.map((p) =>
    p.from_port == null ? 'all' : p.from_port === p.to_port ? String(p.from_port) : `${p.from_port}-${p.to_port}`,
  )
  return [...new Set(parts)].slice(0, 3).join(',')
}
