/**
 * Transform the API graph payload into a compound layout graph for React Flow
 * (spec Section 4). Hierarchy is VPC → subnet → resource; IAM/S3/global nodes
 * stay off the canvas. Network-overlay edges are structural only — ALLOWS
 * edges are deliberately omitted (they are n² spaghetti) and surface through
 * path-check mode instead.
 */

import type { Edge, GraphPayload, Node } from '../../api/types'

export const RESOURCE_WIDTH = 168
export const RESOURCE_HEIGHT = 44

/** Resource types that get their own chip inside a subnet (anything with an
 *  IN_SUBNET edge worth placing on the canvas). */
const CANVAS_TYPES = new Set([
  'instance',
  'db-instance',
  'load-balancer',
  'classic-load-balancer',
  'nat-gateway',
  'vpc-endpoint',
  'function',
  // full-collection expansion — VPC-bound compute/data services
  'eks-cluster',
  'eks-nodegroup',
  'ecs-service',
  'redshift-cluster',
  'elasticache-cluster',
  'msk-cluster',
  'opensearch-domain',
  'efs-mount-target',
])

export interface RfNodeData extends Record<string, unknown> {
  kind: 'vpc' | 'az' | 'subnet' | 'resource' | 'internet' | 'lane'
  label: string
  resourceType?: string
  state?: string | null
  badges?: string[]
  /** subnet-only: availability zone, CIDR, and whether it routes to the internet */
  az?: string
  cidr?: string
  public?: boolean
  /** resource-only: the 2–3 attributes that matter for this type (spec 6.4) */
  attrs?: string[]
  raw?: Node
}

export interface LayoutNode {
  id: string
  parentId?: string
  data: RfNodeData
  width: number
  height: number
}

export interface LayoutEdge {
  id: string
  source: string
  target: string
  kind: 'targets' | 'peering' | 'security' | 'access' | 'gateway'
  label?: string
}

export interface BuiltGraph {
  nodes: LayoutNode[]
  edges: LayoutEdge[]
  /** resource node ids that can be picked as a path endpoint */
  pickable: Set<string>
}

interface Index {
  byId: Map<string, Node>
  out: Map<string, Edge[]>
  inn: Map<string, Edge[]>
}

function index(payload: GraphPayload): Index {
  const byId = new Map(payload.nodes.map((n) => [n.id, n]))
  const out = new Map<string, Edge[]>()
  const inn = new Map<string, Edge[]>()
  for (const e of payload.edges) {
    ;(out.get(e.source_id) ?? out.set(e.source_id, []).get(e.source_id)!).push(e)
    ;(inn.get(e.target_id) ?? inn.set(e.target_id, []).get(e.target_id)!).push(e)
  }
  return { byId, out, inn }
}

const rel = (edges: Edge[] | undefined, r: string) => (edges ?? []).filter((e) => e.relation === r)

export function buildGraph(payload: GraphPayload): BuiltGraph {
  const idx = index(payload)
  const nodes: LayoutNode[] = []
  const edges: LayoutEdge[] = []
  const pickable = new Set<string>()

  // subnet → vpc (vpc CONTAINS subnet)
  const subnetVpc = new Map<string, string>()
  for (const n of payload.nodes) {
    if (n.resource_type !== 'subnet') continue
    const parent = rel(idx.inn.get(n.id), 'CONTAINS').find(
      (e) => idx.byId.get(e.source_id)?.resource_type === 'vpc',
    )
    if (parent) subnetVpc.set(n.id, parent.source_id)
  }

  // resource → subnet (first IN_SUBNET), only canvas types
  const resourceSubnet = new Map<string, string>()
  for (const n of payload.nodes) {
    if (!CANVAS_TYPES.has(n.resource_type)) continue
    const inSubnet = rel(idx.out.get(n.id), 'IN_SUBNET').find((e) =>
      subnetVpc.has(e.target_id),
    )
    if (inSubnet) resourceSubnet.set(n.id, inSubnet.target_id)
  }

  // keep only subnets/vpcs that actually hold canvas resources
  const usedSubnets = new Set(resourceSubnet.values())
  const usedVpcs = new Set([...usedSubnets].map((s) => subnetVpc.get(s)!).filter(Boolean))

  for (const vpcId of usedVpcs) {
    const vpc = idx.byId.get(vpcId)
    if (!vpc) continue
    nodes.push({
      id: vpcId,
      data: { kind: 'vpc', label: vpc.name || vpcId, raw: vpc },
      width: 0,
      height: 0,
    })
  }
  // Availability-zone grouping (spec 6.2): VPC → AZ → subnet, so subnets lay
  // out in AZ columns like Hava. Precompute each subnet's AZ / public flag /
  // badges, create an AZ frame per (vpc, az) that holds a canvas subnet, then
  // reparent subnets under their AZ. Public subnets are pushed before private
  // ones so ELK stacks public over private within the column.
  const azGroupId = (vpcId: string, az: string) => `${vpcId}::az::${az}`
  const subnetAz = new Map<string, string | undefined>()
  const subnetPublic = new Map<string, boolean>()
  const subnetBadges = new Map<string, string[]>()
  for (const subnetId of usedSubnets) {
    const props = (idx.byId.get(subnetId)?.properties ?? {}) as Record<string, unknown>
    const badges = subnetGatewayBadges(idx, subnetId)
    subnetBadges.set(subnetId, badges)
    subnetAz.set(subnetId, asString(props.AvailabilityZone))
    subnetPublic.set(subnetId, badges.includes('igw') || props.MapPublicIpOnLaunch === true)
  }

  const azGroups = new Map<string, { vpcId: string; az: string }>()
  for (const subnetId of usedSubnets) {
    const vpcId = subnetVpc.get(subnetId)
    const az = subnetAz.get(subnetId)
    if (vpcId && az) azGroups.set(azGroupId(vpcId, az), { vpcId, az })
  }
  for (const [azId, { vpcId, az }] of azGroups) {
    nodes.push({ id: azId, parentId: vpcId, data: { kind: 'az', label: az }, width: 0, height: 0 })
  }

  const orderedSubnets = [...usedSubnets].sort(
    (a, b) => Number(subnetPublic.get(b)) - Number(subnetPublic.get(a)),
  )
  for (const subnetId of orderedSubnets) {
    const subnet = idx.byId.get(subnetId)
    const vpcId = subnetVpc.get(subnetId)
    if (!subnet || !vpcId) continue
    const az = subnetAz.get(subnetId)
    const props = subnet.properties as Record<string, unknown>
    nodes.push({
      id: subnetId,
      parentId: az ? azGroupId(vpcId, az) : vpcId,
      data: {
        kind: 'subnet',
        label: subnet.name || subnetId,
        badges: subnetBadges.get(subnetId),
        az,
        cidr: asString(props.CidrBlock),
        public: subnetPublic.get(subnetId),
        raw: subnet,
      },
      width: 0,
      height: 0,
    })
  }
  for (const [resId, subnetId] of resourceSubnet) {
    const res = idx.byId.get(resId)
    if (!res) continue
    pickable.add(resId)
    nodes.push({
      id: resId,
      parentId: subnetId,
      data: {
        kind: 'resource',
        label: res.name || res.id,
        resourceType: res.resource_type,
        state: res.state,
        attrs: resourceAttrs(res),
        raw: res,
      },
      width: RESOURCE_WIDTH,
      height: RESOURCE_HEIGHT,
    })
  }

  // collapsed load-balancer → instance edges (lb ▸ listener ▸ tg ▸ instance)
  for (const lbId of resourceSubnet.keys()) {
    if (idx.byId.get(lbId)?.resource_type !== 'load-balancer') continue
    for (const { target, port } of lbTargets(idx, lbId)) {
      if (!resourceSubnet.has(target)) continue
      edges.push({
        id: `tg:${lbId}->${target}`,
        source: lbId,
        target,
        kind: 'targets',
        label: port ? `:${port}` : undefined,
      })
    }
  }

  // PEERED_WITH between VPCs (dedupe the mirrored pair)
  const seenPeers = new Set<string>()
  for (const vpcId of usedVpcs) {
    for (const e of rel(idx.out.get(vpcId), 'PEERED_WITH')) {
      if (!usedVpcs.has(e.target_id)) continue
      const key = [e.source_id, e.target_id].sort().join('|')
      if (seenPeers.has(key)) continue
      seenPeers.add(key)
      edges.push({ id: `pcx:${key}`, source: e.source_id, target: e.target_id, kind: 'peering' })
    }
  }

  // Security-group connectivity — the "who can talk to whom" lines that were
  // previously invisible on the canvas. An `SG_a ALLOWS SG_b` ingress rule means
  // members of SG_b can reach members of SG_a, so we draw sender→receiver edges
  // between the instances behind each SG, labelled with the port. Self-SG allows
  // are skipped: one SG shared by N instances is n² spaghetti (spec 1.4), which
  // the dedicated Security view will handle deliberately later.
  const sgInstances = new Map<string, string[]>()
  for (const resId of resourceSubnet.keys()) {
    if (idx.byId.get(resId)?.resource_type !== 'instance') continue
    for (const e of rel(idx.out.get(resId), 'SECURED_BY')) {
      ;(sgInstances.get(e.target_id) ?? sgInstances.set(e.target_id, []).get(e.target_id)!).push(
        resId,
      )
    }
  }
  const seenSec = new Set<string>()
  for (const n of payload.nodes) {
    if (n.resource_type !== 'security-group') continue
    for (const allow of rel(idx.out.get(n.id), 'ALLOWS')) {
      const receiverSg = n.id
      const senderSg = allow.target_id
      if (senderSg === receiverSg) continue
      if (idx.byId.get(senderSg)?.resource_type !== 'security-group') continue
      const label = sgPortLabel(allow.properties)
      for (const sender of sgInstances.get(senderSg) ?? []) {
        for (const receiver of sgInstances.get(receiverSg) ?? []) {
          if (sender === receiver) continue
          const key = `${sender}->${receiver}`
          if (seenSec.has(key)) continue
          seenSec.add(key)
          edges.push({ id: `sg:${key}`, source: sender, target: receiver, kind: 'security', label })
        }
      }
    }
  }

  // --- cross-VPC connectivity: Transit Gateway hub + VPN gateways ---------
  // VPC → ATTACHED_TO → tgw-attachment → ATTACHED_TO → transit-gateway collapses
  // to a single VPC→TGW line, so the 4 VPCs read as one hub-and-spoke. VPN
  // gateways (vpn-gateway → ATTACHED_TO → vpc) become an on-prem spur.
  const tgwHubs = new Set<string>()
  const vpcTgw: { vpc: string; tgw: string }[] = []
  const vpnGateways = new Map<string, string>()
  for (const vpcId of usedVpcs) {
    for (const a of rel(idx.out.get(vpcId), 'ATTACHED_TO')) {
      if (idx.byId.get(a.target_id)?.resource_type !== 'tgw-attachment') continue
      for (const t of rel(idx.out.get(a.target_id), 'ATTACHED_TO')) {
        if (idx.byId.get(t.target_id)?.resource_type !== 'transit-gateway') continue
        tgwHubs.add(t.target_id)
        vpcTgw.push({ vpc: vpcId, tgw: t.target_id })
      }
    }
    for (const v of rel(idx.inn.get(vpcId), 'ATTACHED_TO')) {
      if (idx.byId.get(v.source_id)?.resource_type === 'vpn-gateway') {
        vpnGateways.set(v.source_id, vpcId)
      }
    }
  }
  const gatewayTile = (id: string, resourceType: string, fallback: string): void => {
    const node = idx.byId.get(id)
    if (!node) return
    pickable.add(id)
    nodes.push({
      id,
      data: { kind: 'resource', label: node.name || fallback, resourceType, raw: node },
      width: RESOURCE_WIDTH,
      height: RESOURCE_HEIGHT,
    })
  }
  for (const tgwId of tgwHubs) gatewayTile(tgwId, 'transit-gateway', 'transit-gateway')
  for (const { vpc, tgw } of vpcTgw) {
    edges.push({ id: `tgw:${vpc}->${tgw}`, source: vpc, target: tgw, kind: 'gateway', label: 'TGW' })
  }
  for (const [vgwId, vpcId] of vpnGateways) {
    gatewayTile(vgwId, 'vpn-gateway', 'vpn')
    edges.push({ id: `vpn:${vpcId}->${vgwId}`, source: vpcId, target: vgwId, kind: 'gateway', label: 'VPN' })
  }

  // --- IAM access lane (operator ask: "IAM users/roles that have access to the
  // servers by policy should be shown in the topology"). Principals with a
  // CAN_ACCESS edge to an on-canvas resource — or to a regional data store we
  // surface in a side lane — get a tile in an "IAM identities" frame, wired to
  // what they can reach. ---
  const onCanvas = new Set<string>(resourceSubnet.keys())
  const REGIONAL_TARGET_TYPES = new Set([
    'bucket',
    'dynamodb-table',
    'redshift-cluster',
    'elasticache-cluster',
    'opensearch-domain',
    'msk-cluster',
    'efs-file-system',
    'db-cluster',
  ])
  const principals = new Set<string>()
  const regionalTargets = new Set<string>()
  const accessPairs: { source: string; target: string }[] = []
  for (const n of payload.nodes) {
    if (n.resource_type !== 'iam-user' && n.resource_type !== 'role') continue
    for (const e of rel(idx.out.get(n.id), 'CAN_ACCESS')) {
      const tgt = idx.byId.get(e.target_id)
      if (!tgt) continue
      const reachable = onCanvas.has(e.target_id) || REGIONAL_TARGET_TYPES.has(tgt.resource_type)
      if (!reachable) continue
      principals.add(n.id)
      if (!onCanvas.has(e.target_id)) regionalTargets.add(e.target_id)
      accessPairs.push({ source: n.id, target: e.target_id })
    }
  }

  if (principals.size > 0) {
    const laneTile = (id: string, parentId: string): void => {
      const node = idx.byId.get(id)
      if (!node) return
      pickable.add(id)
      nodes.push({
        id,
        parentId,
        data: {
          kind: 'resource',
          label: node.name || node.id,
          resourceType: node.resource_type,
          state: node.state,
          attrs: resourceAttrs(node),
          raw: node,
        },
        width: RESOURCE_WIDTH,
        height: RESOURCE_HEIGHT,
      })
    }
    nodes.push({ id: 'lane::identity', data: { kind: 'lane', label: 'IAM identities' }, width: 0, height: 0 })
    for (const pid of principals) laneTile(pid, 'lane::identity')
    if (regionalTargets.size > 0) {
      nodes.push({ id: 'lane::data', data: { kind: 'lane', label: 'Data & storage' }, width: 0, height: 0 })
      for (const tid of regionalTargets) laneTile(tid, 'lane::data')
    }
    const seenAccess = new Set<string>()
    for (const { source, target } of accessPairs) {
      const key = `${source}->${target}`
      if (seenAccess.has(key)) continue
      seenAccess.add(key)
      edges.push({ id: `acc:${key}`, source, target, kind: 'access' })
    }
  }

  return { nodes, edges, pickable }
}

/** Port label for an SG rule: ":5432", ":8080-8090", or the protocol for
 *  all-ports rules (undefined for "all traffic"). */
function sgPortLabel(props: Record<string, unknown> | undefined): string | undefined {
  const from = props?.from_port as number | null | undefined
  const to = props?.to_port as number | null | undefined
  if (from == null) {
    const proto = props?.protocol
    return typeof proto === 'string' && proto !== '-1' ? `:${proto}` : undefined
  }
  return from === to ? `:${from}` : `:${from}-${to}`
}

function asString(v: unknown): string | undefined {
  return typeof v === 'string' && v.length > 0 ? v : undefined
}

/** The 2–3 attributes worth showing on the node's second line (spec 6.4):
 *  instance type + private IP, RDS engine, ALB scheme, Lambda runtime. */
function resourceAttrs(node: Node): string[] {
  const p = node.properties as Record<string, unknown>
  const pick = (...keys: string[]) =>
    keys.map((k) => asString(p[k])).filter((x): x is string => x !== undefined)
  switch (node.resource_type) {
    case 'instance':
      return pick('InstanceType', 'PrivateIpAddress')
    case 'db-instance':
      return pick('Engine', 'DBInstanceClass')
    case 'load-balancer':
      return pick('Type', 'Scheme')
    case 'function':
      return pick('Runtime')
    case 'nat-gateway':
      return pick('State')
    default:
      return []
  }
}

function subnetGatewayBadges(idx: Index, subnetId: string): string[] {
  const badges = new Set<string>()
  const rtb = rel(idx.out.get(subnetId), 'ASSOCIATED_WITH').find(
    (e) => idx.byId.get(e.target_id)?.resource_type === 'route-table',
  )
  if (!rtb) return []
  for (const route of rel(idx.out.get(rtb.target_id), 'ROUTES_TO')) {
    const t = idx.byId.get(route.target_id)?.resource_type
    if (t === 'internet-gateway') badges.add('igw')
    else if (t === 'nat-gateway') badges.add('nat')
  }
  return [...badges]
}

function lbTargets(idx: Index, lbId: string): { target: string; port: string | null }[] {
  const out: { target: string; port: string | null }[] = []
  for (const listener of rel(idx.out.get(lbId), 'CONTAINS')) {
    for (const tgEdge of rel(idx.out.get(listener.target_id), 'TARGETS')) {
      const port = tgEdge.properties?.port != null ? String(tgEdge.properties.port) : null
      for (const targetEdge of rel(idx.out.get(tgEdge.target_id), 'TARGETS')) {
        out.push({ target: targetEdge.target_id, port })
      }
    }
  }
  return out
}
