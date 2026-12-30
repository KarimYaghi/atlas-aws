/** Timeline tab (Phase 6 spec 2.5 + Section 4): the same question from two
 *  angles on one page — "what does AWS say changed" (graph diff) and "who
 *  changed it" (CloudTrail). One window control drives both, so diff rows can
 *  link to CloudTrail events in the same window as CANDIDATE matches. */

import { History } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useParams } from 'react-router'

import { useDiff, useRuns, useTimeline } from '../../api/queries'
import type { TimelineEvent } from '../../api/types'
import { EmptyState } from '../../components/EmptyState'
import { Select } from '../../components/Select'
import { utcStamp } from '../../lib/format'
import { ResourceDrawer } from '../resource/ResourceDrawer'
import { ActivityView } from './ActivityView'
import { DiffView } from './DiffView'

const WINDOWS = [
  { key: '24h', label: '24h' },
  { key: '7d', label: '7d' },
  { key: '30d', label: '30d' },
] as const

export function TimelinePage() {
  const { alias } = useParams()
  const runsQ = useRuns(alias)
  const runs = useMemo(() => runsQ.data?.runs ?? [], [runsQ.data])

  // window shortcut ('24h'…) or an explicit older run id
  const [windowKey, setWindowKey] = useState<string>('24h')
  const [runA, setRunA] = useState<string>('') // '' = use the window
  const [includeNoise, setIncludeNoise] = useState(false)
  const [drawerId, setDrawerId] = useState<string | null>(null)
  const [eventName, setEventName] = useState('')
  const [username, setUsername] = useState('')

  const diffParams = runA ? { a: runA, includeNoise } : { since: windowKey, includeNoise }
  const diffQ = useDiff(alias, diffParams, { enabled: runs.length > 0 })

  // the activity window follows the diff: explicit runs → between them;
  // window mode → the same relative window
  const timelineParams = useMemo(() => {
    if (runA && diffQ.data) {
      return {
        since: diffQ.data.run_a.started_at,
        until: diffQ.data.run_b.finished_at ?? diffQ.data.run_b.started_at,
        eventName: eventName || undefined,
        username: username || undefined,
        limit: 200,
      }
    }
    return {
      since: windowKey,
      eventName: eventName || undefined,
      username: username || undefined,
      limit: 200,
    }
  }, [runA, diffQ.data, windowKey, eventName, username])
  const timelineQ = useTimeline(alias, timelineParams)

  const eventsByNode = useMemo(() => {
    const map = new Map<string, TimelineEvent[]>()
    for (const event of timelineQ.data?.events ?? []) {
      for (const nodeId of event.matched_node_ids) {
        const bucket = map.get(nodeId) ?? []
        bucket.push(event)
        map.set(nodeId, bucket)
      }
    }
    return map
  }, [timelineQ.data])

  const noRuns = runsQ.data !== undefined && runs.length === 0

  return (
    <div className="flex h-full min-h-0">
      <section className="flex min-w-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pt-4 pb-6">
        <header className="flex flex-col gap-0.5">
          <p className="eyebrow font-mono">What changed · who changed it</p>
          <h1 className="font-display text-2xl font-medium text-hi">Timeline</h1>
        </header>

        {noRuns ? (
          <EmptyState
            icon={History}
            title="No collections yet"
            message="The timeline compares collection snapshots — run at least one collection first."
          />
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex overflow-hidden rounded border border-line" role="group"
                aria-label="Compare window">
                {WINDOWS.map(({ key, label }) => (
                  <button
                    key={key}
                    onClick={() => {
                      setWindowKey(key)
                      setRunA('')
                    }}
                    className={`px-2.5 py-1 font-mono text-xs transition-colors duration-150 ${
                      !runA && windowKey === key
                        ? 'bg-ink-2 text-hi'
                        : 'text-lo hover:bg-ink-2 hover:text-hi'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <span className="text-xs text-lo">or compare latest against</span>
              <Select
                ariaLabel="Older run"
                placeholder="pick an earlier run"
                mono
                value={runA}
                onChange={setRunA}
                options={runs.slice(1).map((run) => ({
                  value: run.id,
                  label: `${utcStamp(run.started_at)} · ${run.status} · ${run.id.slice(0, 8)}`,
                }))}
              />
              {diffQ.data && (
                <span className="font-mono text-2xs text-lo">
                  {diffQ.data.run_a.id.slice(0, 8)} → {diffQ.data.run_b.id.slice(0, 8)}
                </span>
              )}
            </div>

            <section aria-label="Graph changes" className="flex flex-col gap-2">
              <h2 className="eyebrow font-mono">Changes · graph diff</h2>
              {runs.length < 2 && !diffQ.data ? (
                <p className="rounded border border-line px-3 py-2 text-xs text-lo">
                  Only one collection exists — a diff needs two. Run another collection and
                  come back.
                </p>
              ) : (
                <DiffView
                  diff={diffQ.data}
                  isPending={diffQ.isPending}
                  error={diffQ.error}
                  onRetry={() => void diffQ.refetch()}
                  eventsByNode={eventsByNode}
                  onOpenNode={setDrawerId}
                  includeNoise={includeNoise}
                  onToggleNoise={setIncludeNoise}
                />
              )}
            </section>

            <section aria-label="CloudTrail activity" className="flex flex-col gap-2">
              <h2 className="eyebrow font-mono">Activity · CloudTrail (candidate matches)</h2>
              <ActivityView
                result={timelineQ.data}
                isPending={timelineQ.isPending}
                isRefreshing={timelineQ.isFetching && !timelineQ.isPending}
                error={timelineQ.error}
                onRetry={() => void timelineQ.refetch()}
                onOpenNode={setDrawerId}
                eventName={eventName}
                username={username}
                onEventName={setEventName}
                onUsername={setUsername}
              />
            </section>
          </>
        )}
      </section>

      {alias && drawerId && (
        <ResourceDrawer
          alias={alias}
          nodeId={drawerId}
          onClose={() => setDrawerId(null)}
          onNavigate={setDrawerId}
        />
      )}
    </div>
  )
}
