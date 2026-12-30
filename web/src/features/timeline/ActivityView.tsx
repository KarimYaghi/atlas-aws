/** CloudTrail activity (Phase 6 spec Section 4): who changed what, when.
 *  Write events only; node matches are CANDIDATES (name + time heuristic) and
 *  the UI says so. ATLAS's own enablement applies carry an ATLAS badge tying
 *  them to their plan — the audit loop, closed. */

import { CloudOff } from 'lucide-react'

import type { TimelineResult } from '../../api/types'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { utcStamp } from '../../lib/format'

interface ActivityViewProps {
  result: TimelineResult | undefined
  isPending: boolean
  isRefreshing: boolean
  error: Error | null
  onRetry: () => void
  onOpenNode: (id: string) => void
  eventName: string
  username: string
  onEventName: (v: string) => void
  onUsername: (v: string) => void
}

const inputClass =
  'h-7 rounded border border-line bg-ink-0 px-2 font-mono text-xs text-hi placeholder:text-lo focus:border-accent focus:outline-none'

export function ActivityView({
  result,
  isPending,
  isRefreshing,
  error,
  onRetry,
  onOpenNode,
  eventName,
  username,
  onEventName,
  onUsername,
}: ActivityViewProps) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <input
          value={eventName}
          onChange={(e) => onEventName(e.target.value)}
          placeholder="event name (exact, e.g. RunInstances)"
          className={`${inputClass} w-64`}
        />
        <input
          value={username}
          onChange={(e) => onUsername(e.target.value)}
          placeholder="user contains…"
          className={`${inputClass} w-44`}
        />
        {isRefreshing && <span className="font-mono text-2xs text-lo">refreshing…</span>}
      </div>

      {result?.clamped_to_history && (
        <p className="font-mono text-2xs text-lo">
          CloudTrail Event history covers 90 days — the window was clamped to that horizon.
        </p>
      )}
      {result?.region_failures.map((f) => (
        <p
          key={f.region}
          className="rounded border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn"
        >
          {f.region}: lookup failed — showing cached events only. {f.error}
        </p>
      ))}

      {isPending && (
        <div className="flex flex-col gap-2">
          <Skeleton className="h-8 w-full bg-ink-2" />
          <Skeleton className="h-8 w-full bg-ink-2" />
          <Skeleton className="h-8 w-full bg-ink-2" />
        </div>
      )}
      {error && <ErrorPanel message={error.message} onRetry={onRetry} />}

      {result && result.events.length === 0 && !isPending && (
        <div className="rounded-lg border border-line">
          <EmptyState
            icon={CloudOff}
            title="No write events in this window"
            message="CloudTrail recorded no matching management writes for this account and time range."
          />
        </div>
      )}

      {result && result.events.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-line">
          {result.events.map((event) => (
            <div
              key={event.event_id}
              className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-line/50 px-3 py-2 first:border-t-0"
            >
              <span className="font-mono text-2xs whitespace-nowrap text-lo">
                {utcStamp(event.event_time)}
              </span>
              <span className="text-sm font-medium text-hi">{event.event_name}</span>
              {event.error_code && (
                <span
                  title="The call failed — CloudTrail records the attempt"
                  className="rounded border border-danger/40 px-1 font-mono text-2xs text-danger"
                >
                  {event.error_code}
                </span>
              )}
              <span className="font-mono text-xs text-lo" title={event.user_arn}>
                {event.username || '—'}
              </span>
              {event.atlas_plan_prefix && (
                <span
                  title={`Change made by ATLAS itself — enablement plan ${event.atlas_plan_prefix}`}
                  className="rounded bg-accent/15 px-1.5 py-0.5 font-mono text-2xs text-accent"
                >
                  ATLAS · plan {event.atlas_plan_prefix}
                </span>
              )}
              {event.source_ip && (
                <span className="font-mono text-2xs text-lo/70">{event.source_ip}</span>
              )}
              <span className="flex flex-wrap items-center gap-1">
                {event.resources.slice(0, 4).map((resource, i) => {
                  const matched = event.matched_node_ids.find(
                    (id) =>
                      id === resource.name ||
                      id.endsWith(`/${resource.name}`) ||
                      id.endsWith(`:${resource.name}`),
                  )
                  return matched ? (
                    <button
                      key={`${resource.name}-${i}`}
                      onClick={() => onOpenNode(matched)}
                      title="Candidate match in the latest graph (name heuristic) — open resource"
                      className="rounded border border-line bg-ink-2 px-1.5 py-0.5 font-mono text-2xs text-hi transition-colors duration-150 hover:border-accent"
                    >
                      {resource.name}
                    </button>
                  ) : (
                    <span
                      key={`${resource.name}-${i}`}
                      title={resource.type}
                      className="rounded border border-line/60 px-1.5 py-0.5 font-mono text-2xs text-lo"
                    >
                      {resource.name}
                    </span>
                  )
                })}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
