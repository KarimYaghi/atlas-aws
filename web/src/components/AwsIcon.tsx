/**
 * Official AWS Architecture Icons (DESIGN_V2_SPEC Section 3).
 * Resolution data lives in lib/awsIcons.ts; this file is components only.
 *
 * Unknown types get a labelled generic fallback — never a blank square.
 * Sizes come from tokens (--icon-sm/md/lg in tokens.css), no arbitrary pixels.
 */

import { awsIconUrl, humanLabel, type AwsIconFamily } from '../lib/awsIcons'

export type AwsIconSize = 'sm' | 'md' | 'lg'

export interface AwsIconProps {
  /** resource_type, service key, or Phase 5 service key */
  type: string
  family: AwsIconFamily
  size?: AwsIconSize
  /** node name — used to resolve service-status rows to their service icon */
  name?: string
  className?: string
}

/** Labelled generic fallback — never a blank square (spec 3.3). */
function FallbackIcon({
  type,
  size,
  className,
}: {
  type: string
  size: AwsIconSize
  className?: string
}) {
  const initials = type
    .split(/[-_ ]/)
    .map((part) => part[0] ?? '')
    .join('')
    .slice(0, 2)
    .toUpperCase()
  return (
    <span
      role="img"
      aria-label={humanLabel(type)}
      title={type}
      style={{ width: `var(--icon-${size})`, height: `var(--icon-${size})` }}
      className={`inline-flex shrink-0 items-center justify-center rounded-sm border border-line bg-ink-2 font-mono text-2xs text-lo select-none ${className ?? ''}`}
    >
      {initials || '?'}
    </span>
  )
}

export function AwsIcon({ type, family, size = 'md', name, className }: AwsIconProps) {
  const url = awsIconUrl(type, family, name)
  if (!url) return <FallbackIcon type={type} size={size} className={className} />
  return (
    <img
      src={url}
      role="img"
      aria-label={humanLabel(type)}
      title={humanLabel(type)}
      draggable={false}
      style={{ width: `var(--icon-${size})`, height: `var(--icon-${size})` }}
      className={`shrink-0 select-none ${className ?? ''}`}
    />
  )
}
