/**
 * Run ELK layout for a BuiltGraph and return positioned React Flow nodes/edges.
 * Layout runs in a web worker (spec Section 4); if the worker fails or is slow
 * to load, we fall back to a lazily-imported main-thread ELK so the canvas
 * always renders. Compound nodes (VPC/subnet groups) become React Flow parent
 * nodes; their children carry relative positions, as React Flow expects.
 */

import type { Edge as RfEdge, Node as RfNode } from '@xyflow/react'
import { useEffect, useRef, useState } from 'react'

import type { BuiltGraph, LayoutNode, RfNodeData } from './graph'

interface ElkNode {
  id: string
  width?: number
  height?: number
  x?: number
  y?: number
  layoutOptions?: Record<string, string>
  children?: ElkNode[]
  edges?: { id: string; sources: string[]; targets: string[] }[]
}

const WORKER_TIMEOUT_MS = 2500

// Per-group layout, recursive (each compound laid out on its own) so we can give
// each level its own direction — the trick that produces Hava-style AZ columns:
//   VPC   → DOWN  : unconnected AZ frames spread left-to-right (AZ columns)
//   AZ    → RIGHT : unconnected subnets stack top-to-bottom (public over private)
//   subnet→ DOWN  : resource tiles spread left-to-right (a row)
// Header room via top padding; subnet cards carry two header lines.
const DEFAULT_PADDING = '[top=38,left=16,bottom=16,right=16]'
const PADDING: Record<string, string> = {
  // extra top room so the VPC / AZ labels sit clear of the frames nested below
  vpc: DEFAULT_PADDING,
  az: '[top=42,left=12,bottom=14,right=12]',
  subnet: '[top=56,left=14,bottom=14,right=14]',
}
const DIRECTION: Record<string, string> = { vpc: 'DOWN', az: 'RIGHT', subnet: 'DOWN' }

function groupOptions(kind: string): Record<string, string> {
  return {
    'elk.algorithm': 'layered',
    'elk.direction': DIRECTION[kind] ?? 'DOWN',
    'elk.padding': PADDING[kind] ?? DEFAULT_PADDING,
    'elk.spacing.nodeNode': '18',
    'elk.layered.spacing.nodeNodeBetweenLayers': '22',
    // children have no edges among them, so keep them in ONE layer (a clean
    // row/column) instead of packing disconnected components into a grid…
    'elk.separateConnectedComponents': 'false',
    // …and order that layer by the model, so public subnets stay on top
    'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
    'elk.layered.crossingMinimization.forceNodeModelOrder': 'true',
  }
}

function toElkGraph(built: BuiltGraph): ElkNode {
  const childrenOf = new Map<string, LayoutNode[]>()
  for (const n of built.nodes) {
    const key = n.parentId ?? '__root__'
    ;(childrenOf.get(key) ?? childrenOf.set(key, []).get(key)!).push(n)
  }
  const build = (n: LayoutNode): ElkNode => {
    const kids = childrenOf.get(n.id) ?? []
    if (kids.length === 0) return { id: n.id, width: n.width, height: n.height }
    return { id: n.id, layoutOptions: groupOptions(n.data.kind), children: kids.map(build) }
  }
  // ELK positions the nested groups structurally; the connectivity edges are
  // drawn by React Flow over the result, so they are deliberately NOT fed to
  // ELK (which would otherwise fight the grouping and need hierarchical-edge
  // routing across four levels).
  return {
    id: '__root__',
    layoutOptions: {
      'elk.algorithm': 'layered',
      'elk.direction': 'DOWN',
      'elk.spacing.nodeNode': '32',
      'elk.padding': '[top=16,left=16,bottom=16,right=16]',
    },
    children: (childrenOf.get('__root__') ?? []).map(build),
  }
}

function flatten(
  elk: ElkNode,
  byId: Map<string, LayoutNode>,
  parentId: string | undefined,
  acc: RfNode<RfNodeData>[],
): void {
  for (const child of elk.children ?? []) {
    const meta = byId.get(child.id)
    if (meta) {
      acc.push({
        id: child.id,
        type: meta.data.kind === 'resource' ? 'resource' : 'group',
        position: { x: child.x ?? 0, y: child.y ?? 0 },
        data: meta.data,
        ...(parentId ? { parentId, extent: 'parent' as const } : {}),
        style: { width: child.width, height: child.height },
        draggable: meta.data.kind === 'resource',
        selectable: meta.data.kind === 'resource',
      })
    }
    flatten(child, byId, child.id, acc)
  }
}

/** Lazily-imported main-thread ELK, shared across fallback calls. */
let mainThreadElk: { layout(g: ElkNode): Promise<ElkNode> } | null = null
async function layoutOnMainThread(graph: ElkNode): Promise<ElkNode> {
  if (!mainThreadElk) {
    const mod = await import('elkjs/lib/elk.bundled.js')
    const ELK = mod.default
    mainThreadElk = new ELK() as unknown as { layout(g: ElkNode): Promise<ElkNode> }
  }
  return mainThreadElk.layout(graph)
}

export interface LayoutResult {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
  loading: boolean
}

export function useLayout(built: BuiltGraph | undefined): LayoutResult {
  const workerRef = useRef<Worker | null>(null)
  const reqRef = useRef(0)
  const [result, setResult] = useState<LayoutResult>({ nodes: [], edges: [], loading: true })

  useEffect(() => {
    try {
      workerRef.current = new Worker(new URL('./elk.worker.ts', import.meta.url), {
        type: 'module',
      })
    } catch {
      workerRef.current = null
    }
    return () => workerRef.current?.terminate()
  }, [])

  useEffect(() => {
    if (!built) return
    const reqId = ++reqRef.current
    const graph = toElkGraph(built)
    setResult((r) => ({ ...r, loading: true }))

    let settled = false
    const finish = (layout: ElkNode) => {
      if (settled || reqId !== reqRef.current) return
      settled = true
      const byId = new Map(built.nodes.map((n) => [n.id, n]))
      const nodes: RfNode<RfNodeData>[] = []
      flatten(layout, byId, undefined, nodes)
      const edges: RfEdge[] = built.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        data: { kind: e.kind, label: e.label },
      }))
      setResult({ nodes, edges, loading: false })
    }
    const fallback = () => {
      if (settled) return
      void layoutOnMainThread(graph)
        .then(finish)
        .catch(() => setResult((r) => ({ ...r, loading: false })))
    }

    const worker = workerRef.current
    let timer: number | undefined
    if (worker) {
      const onMessage = (event: MessageEvent) => {
        if (event.data?.id !== reqId) return
        window.clearTimeout(timer)
        if (event.data.ok) finish(event.data.layout as ElkNode)
        else fallback()
      }
      worker.addEventListener('message', onMessage)
      worker.onerror = () => {
        window.clearTimeout(timer)
        fallback()
      }
      timer = window.setTimeout(fallback, WORKER_TIMEOUT_MS)
      worker.postMessage({ id: reqId, graph })
      return () => {
        window.clearTimeout(timer)
        worker.removeEventListener('message', onMessage)
      }
    }
    fallback()
    return undefined
  }, [built])

  return result
}
