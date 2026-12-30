/** draw.io export (Phase 6 spec Section 7): uncompressed mxGraphModel XML.
 *  Each node is an mxCell vertex with geometry from the ELK layout; VPC and
 *  subnet groups are parent cells so the grouping survives the round trip
 *  (React Flow child positions are parent-relative, exactly like mxGeometry).
 *  This is the export that matters commercially: a PNG is a picture, a
 *  .drawio is an artifact the client's own team can edit. */

import type { Edge as RfEdge, Node as RfNode } from '@xyflow/react'

import { awsIconUrl } from '../../lib/awsIcons'
import type { RfNodeData } from './graph'
import { download, exportFilename, titleLines, type ExportMeta } from './exportMeta'

// ATLAS palette, resolved to hex — draw.io cannot read CSS variables
const INK_1 = '#131b2e'
const INK_2 = '#1b2440'
const LINE = '#26314f'
const HI = '#eaeef7'
const LO = '#8b97b1'
const AMBER = '#e8a33d'

const FONT = 'fontFamily=JetBrains Mono;'

const STYLE: Record<string, string> = {
  vpc:
    'rounded=0;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingLeft=8;spacingTop=4;' +
    `fillColor=${INK_1};strokeColor=${AMBER};fontColor=${LO};fontSize=11;` +
    `container=1;collapsible=0;${FONT}`,
  subnet:
    'rounded=0;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingLeft=8;spacingTop=4;' +
    `fillColor=${INK_2};strokeColor=${LINE};dashed=1;fontColor=${LO};fontSize=10;` +
    `container=1;collapsible=0;${FONT}`,
  resource:
    'rounded=1;whiteSpace=wrap;html=1;' +
    `fillColor=${INK_2};strokeColor=${LINE};fontColor=${HI};fontSize=11;${FONT}`,
  edgeTargets:
    `endArrow=block;endSize=6;html=1;strokeColor=${LO};fontColor=${LO};fontSize=10;${FONT}`,
  edgePeering:
    `endArrow=none;dashed=1;html=1;strokeColor=${AMBER};fontColor=${LO};fontSize=10;${FONT}`,
  title: `text;html=1;align=left;verticalAlign=top;fontColor=${HI};fontSize=13;${FONT}`,
}

function esc(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function num(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

/** AWS service icons embedded as base64 data URIs, one fetch per distinct
 *  type. The export is a client-facing artifact — generic boxes there are a
 *  wasted opportunity (Design V2 spec 3.3). Icons that fail to load degrade
 *  to the plain style rather than failing the export. */
async function iconDataUris(nodes: RfNode<RfNodeData>[]): Promise<Map<string, string>> {
  const types = new Set<string>()
  for (const node of nodes) {
    if (node.data.kind === 'resource' && node.data.resourceType) types.add(node.data.resourceType)
  }
  const icons = new Map<string, string>()
  await Promise.all(
    [...types].map(async (type) => {
      const url = awsIconUrl(type, 'service')
      if (!url) return
      try {
        const svg = await (await fetch(url)).text()
        // draw.io style syntax: data:image/svg+xml,<base64> — comma form,
        // no ";base64", because ";" terminates a style key
        icons.set(type, `data:image/svg+xml,${btoa(svg)}`)
      } catch {
        /* plain style fallback */
      }
    }),
  )
  return icons
}

export function buildDrawioXml(
  nodes: RfNode<RfNodeData>[],
  edges: RfEdge[],
  meta: ExportMeta,
  icons: Map<string, string> = new Map(),
): string {
  const cells: string[] = ['<mxCell id="0" />', '<mxCell id="1" parent="0" />']
  const exported = new Set<string>()

  // title block above the drawing (margin annotation, cartographic style)
  const rootNodes = nodes.filter((n) => !n.parentId)
  const minX = Math.min(0, ...rootNodes.map((n) => n.position.x))
  const minY = Math.min(0, ...rootNodes.map((n) => n.position.y))
  const [line1, line2] = titleLines(meta)
  cells.push(
    `<mxCell id="atlas-title" value="${esc(`${line1}\n${line2}`)}" style="${STYLE.title}" ` +
      `vertex="1" parent="1"><mxGeometry x="${minX}" y="${minY - 72}" width="560" height="44" ` +
      'as="geometry" /></mxCell>',
  )

  for (const node of nodes) {
    const kind = node.data.kind
    let style = STYLE[kind === 'internet' ? 'resource' : kind]
    if (!style) continue
    const icon = kind === 'resource' ? icons.get(node.data.resourceType ?? '') : undefined
    if (icon) {
      style =
        `shape=label;image=${icon};imageAlign=left;imageVerticalAlign=middle;` +
        `imageWidth=20;imageHeight=20;spacingLeft=28;align=left;${STYLE.resource}`
    }
    exported.add(node.id)
    const label =
      kind === 'resource'
        ? `${node.data.label}\n${node.data.resourceType ?? ''}`
        : node.data.label
    const parent = node.parentId ? esc(node.parentId) : '1'
    const width = num(node.style?.width, node.width ?? 168)
    const height = num(node.style?.height, node.height ?? 44)
    cells.push(
      `<mxCell id="${esc(node.id)}" value="${esc(label)}" style="${style}" vertex="1" ` +
        `parent="${parent}"><mxGeometry x="${Math.round(node.position.x)}" ` +
        `y="${Math.round(node.position.y)}" width="${Math.round(width)}" ` +
        `height="${Math.round(height)}" as="geometry" /></mxCell>`,
    )
  }

  let edgeSeq = 0
  for (const edge of edges) {
    if (!exported.has(edge.source) || !exported.has(edge.target)) continue
    const kind = (edge.data as { kind?: string } | undefined)?.kind
    const label = (edge.data as { label?: string } | undefined)?.label
    const style = kind === 'peering' ? STYLE.edgePeering : STYLE.edgeTargets
    cells.push(
      `<mxCell id="atlas-edge-${edgeSeq++}" ${label ? `value="${esc(label)}" ` : ''}` +
        `style="${style}" edge="1" parent="1" source="${esc(edge.source)}" ` +
        `target="${esc(edge.target)}"><mxGeometry relative="1" as="geometry" /></mxCell>`,
    )
  }

  return (
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    `<mxfile host="atlas" agent="atlas-export" version="24.0.0">\n` +
    `  <diagram name="${esc(meta.alias)} topology" id="atlas-topology">\n` +
    '    <mxGraphModel dx="800" dy="600" grid="0" gridSize="10" guides="1" tooltips="1" ' +
    'connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1600" ' +
    'pageHeight="1200" math="0" shadow="0">\n      <root>\n        ' +
    cells.join('\n        ') +
    '\n      </root>\n    </mxGraphModel>\n  </diagram>\n</mxfile>\n'
  )
}

export async function exportDrawio(
  nodes: RfNode<RfNodeData>[],
  edges: RfEdge[],
  meta: ExportMeta,
): Promise<void> {
  const xml = buildDrawioXml(nodes, edges, meta, await iconDataUris(nodes))
  const blob = new Blob([xml], { type: 'application/xml' })
  const url = URL.createObjectURL(blob)
  try {
    download(exportFilename(meta, 'drawio'), url)
  } finally {
    // let the click land before revoking
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}
