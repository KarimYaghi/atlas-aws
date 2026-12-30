/**
 * React Flow canvas: compound VPC/subnet groups, resource chips, minimap,
 * zoom-to-fit on load, label virtualization below 0.5 zoom (spec Section 4).
 */

import {
  Background,
  BackgroundVariant,
  Controls,
  type Edge as RfEdge,
  MiniMap,
  type Node as RfNode,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useEffect } from 'react'

import type { RfNodeData } from './graph'
import { GroupNode, InternetNode, ResourceNode } from './nodes'

const nodeTypes = { resource: ResourceNode, group: GroupNode, internet: InternetNode }

const c = (token: string) => `var(--color-${token})`

function FitOnChange({ count }: { count: number }) {
  const { fitView } = useReactFlow()
  useEffect(() => {
    if (count > 0) void fitView({ padding: 0.2, duration: 300 })
  }, [count, fitView])
  return null
}

interface Props {
  nodes: RfNode<RfNodeData>[]
  edges: RfEdge[]
  reducedMotion: boolean
  onNodeClick: (id: string) => void
  onPaneClick: () => void
  selectedId: string | null
}

export function TopologyCanvas({
  nodes,
  edges,
  reducedMotion,
  onNodeClick,
  onPaneClick,
  selectedId,
}: Props) {
  const painted = nodes.map((n) => ({ ...n, selected: n.id === selectedId }))
  return (
    <ReactFlowProvider>
      <ReactFlow
        nodes={painted}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_e, node) => {
          if ((node.data as RfNodeData).kind === 'resource') onNodeClick(node.id)
        }}
        onPaneClick={onPaneClick}
        onlyRenderVisibleElements
        minZoom={0.15}
        maxZoom={2}
        nodesDraggable
        nodesConnectable={false}
        fitView
        proOptions={{ hideAttribution: true }}
        elevateEdgesOnSelect
      >
        <FitOnChange count={nodes.length} />
        <Background variant={BackgroundVariant.Dots} gap={24} size={1} color={c('line')} />
        <Controls showInteractive={false} />
        <MiniMap
          pannable
          zoomable
          ariaLabel="Topology minimap"
          maskColor="rgba(15,15,17,0.7)"
          style={{ background: c('ink-1'), border: `1px solid ${c('line')}` }}
          nodeColor={(n) => nodeMiniColor(n.data as RfNodeData)}
        />
      </ReactFlow>
      {reducedMotion && null}
    </ReactFlowProvider>
  )
}

function nodeMiniColor(data: RfNodeData): string {
  if (data.highlight === 'exposed' || data.highlight === 'block') return c('danger')
  if (data.highlight === 'pass') return c('ok')
  if (data.kind === 'resource') return c('lo')
  return c('line')
}
