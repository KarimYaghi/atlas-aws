/**
 * React Flow node renderers in the Phase 2 token language (spec Section 4):
 * a 168×44 resource chip, VPC/subnet group frames, and the internet node used
 * by the exposure overlay. Handles are hidden — edges attach but no ports show.
 */

import { Handle, Position, type NodeProps } from '@xyflow/react'

import { AwsIcon } from '../../components/AwsIcon'
import { StatusDot } from '../../components/StatusDot'
import type { RfNodeData } from './graph'

type Highlight = 'pass' | 'block' | 'unknown' | 'exposed' | undefined

const HIGHLIGHT_RING: Record<string, string> = {
  pass: 'ring-2 ring-ok',
  block: 'ring-2 ring-danger',
  unknown: 'ring-2 ring-lo',
  exposed: 'ring-2 ring-danger',
}

function HiddenHandles() {
  return (
    <>
      <Handle type="target" position={Position.Top} className="!bg-transparent !border-0" />
      <Handle type="source" position={Position.Bottom} className="!bg-transparent !border-0" />
    </>
  )
}

export function ResourceNode({ data, selected }: NodeProps) {
  const d = data as RfNodeData
  const highlight = d.highlight as Highlight
  const dim = d.dim === true
  const badge = d.portBadge as string | undefined
  // second line: the attributes that matter for this type (spec 6.4), with the
  // bare resource_type as the fallback when we have nothing richer to show
  const attrs = d.attrs as string[] | undefined
  const secondLine = attrs && attrs.length > 0 ? attrs.join(' · ') : d.resourceType

  return (
    <div
      className={`group relative flex h-[44px] w-[168px] items-center gap-2.5 rounded-md border bg-ink-1 px-2.5 transition-opacity duration-150 ${
        selected ? 'border-accent ring-2 ring-accent' : 'border-line'
      } ${highlight ? HIGHLIGHT_RING[highlight] : ''} ${dim ? 'opacity-35' : ''}`}
      title={secondLine ? `${d.label} — ${secondLine}` : d.label}
    >
      <HiddenHandles />
      {/* service family on the canvas: the filled square IS the identity (spec 3.2).
          node-icon-3d gives it static depth + a lift/tilt when the node is hovered. */}
      <AwsIcon
        type={d.resourceType ?? ''}
        name={d.label}
        family="service"
        size="lg"
        className="node-icon-3d rounded-[3px]"
      />
      <div className="flex min-w-0 flex-col">
        <span className="truncate font-mono text-xs text-hi">{d.label}</span>
        <span className="flex items-center gap-1 text-2xs text-lo">
          <StatusDot state={d.state ?? null} showLabel={false} />
          <span className="truncate">{secondLine}</span>
        </span>
      </div>
      {badge && (
        <span className="absolute -top-2 right-2 rounded bg-danger px-1 font-mono text-2xs text-ink-0">
          {badge}
        </span>
      )}
    </div>
  )
}

export function GroupNode({ data }: NodeProps) {
  const d = data as RfNodeData
  const dim = d.dim === true ? 'opacity-40' : ''

  if (d.kind === 'vpc') {
    return (
      <div className={`h-full w-full rounded-lg border border-line bg-ink-1/30 ${dim}`}>
        <HiddenHandles />
        <div className="flex items-center gap-2 px-3 pt-1.5">
          <span className="font-mono text-2xs tracking-[0.08em] text-lo uppercase">VPC</span>
          <span className="truncate font-mono text-2xs text-hi">{d.label}</span>
        </div>
      </div>
    )
  }

  // Identity / data lane — a non-VPC frame (IAM principals, regional data
  // stores) tied to resources by CAN_ACCESS edges.
  if (d.kind === 'lane') {
    return (
      <div className={`h-full w-full rounded-lg border border-accent/40 bg-ink-1/40 ${dim}`}>
        <HiddenHandles />
        <div className="flex items-center gap-2 px-3 pt-1.5">
          <span className="font-mono text-2xs tracking-[0.08em] text-accent uppercase">
            {d.label}
          </span>
        </div>
      </div>
    )
  }

  // Availability-zone column frame — a light dashed container labelled with the
  // AZ, holding that zone's public and private subnet cards.
  if (d.kind === 'az') {
    return (
      <div className={`h-full w-full rounded-lg border border-dashed border-line/50 ${dim}`}>
        <HiddenHandles />
        <div className="px-3 pt-1">
          <span className="font-mono text-2xs tracking-[0.08em] text-lo lowercase">{d.label}</span>
        </div>
      </div>
    )
  }

  // Subnet card, Hava-style: public subnets get a solid frame, private ones a
  // dashed frame; header carries public/private, AZ, gateway badges, then the
  // name and CIDR on a second line.
  const isPublic = d.public === true
  const badges = d.badges as string[] | undefined
  return (
    <div
      className={`h-full w-full rounded-lg border bg-ink-2/20 ${
        isPublic ? 'border-line' : 'border-dashed border-line/70'
      } ${dim}`}
    >
      <HiddenHandles />
      <div className="flex flex-col gap-0.5 px-3 pt-1.5">
        <div className="flex items-center gap-2">
          <span
            className={`font-mono text-2xs tracking-[0.08em] uppercase ${isPublic ? 'text-hi' : 'text-lo'}`}
          >
            {isPublic ? 'public' : 'private'}
          </span>
          {d.az && <span className="font-mono text-2xs text-lo lowercase">{d.az}</span>}
          {badges && badges.length > 0 && (
            <span className="ml-auto flex gap-1">
              {badges.map((b) => (
                <span
                  key={b}
                  className="rounded border border-line px-1 font-mono text-2xs text-lo uppercase"
                >
                  {b}
                </span>
              ))}
            </span>
          )}
        </div>
        <div className="flex items-baseline gap-2">
          <span className="truncate font-mono text-2xs text-hi">{d.label}</span>
          {d.cidr && <span className="shrink-0 font-mono text-2xs text-lo">{d.cidr}</span>}
        </div>
      </div>
    </div>
  )
}

export function InternetNode({ data }: NodeProps) {
  const d = data as RfNodeData
  return (
    <div className="flex h-[44px] w-[168px] items-center gap-2 rounded-md border border-danger bg-ink-1 px-2.5">
      <HiddenHandles />
      <AwsIcon type="cidr" family="resource" size="sm" />
      <span className="truncate font-mono text-xs text-hi">{d.label}</span>
    </div>
  )
}
