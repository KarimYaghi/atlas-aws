/** Diff view (Phase 6 spec 2.5): sections by significance, security expanded,
 *  cosmetic collapsed. Each change renders before → after in mono with the
 *  delta accent; CloudTrail events in the same window attach to rows as
 *  CANDIDATE matches — a name+time heuristic, never asserted causation. */

import { ChevronRight, ScanSearch } from 'lucide-react'
import { useState } from 'react'

import type {
  EdgeChange,
  GraphDiff,
  Node,
  NodeChange,
  Significance,
  TimelineEvent,
} from '../../api/types'
import { Badge } from '../../components/Badge'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { utcTime } from '../../lib/format'
import { SIGNIFICANCE_DOT, SIGNIFICANCE_LABEL, SIGNIFICANCE_ORDER } from './significance'

interface DiffViewProps {
  diff: GraphDiff | undefined
  isPending: boolean
  error: Error | null
  onRetry: () => void
  eventsByNode: Map<string, TimelineEvent[]>
  onOpenNode: (id: string) => void
  includeNoise: boolean
  onToggleNoise: (v: boolean) => void
}

function fmt(value: unknown): string {
  if (value === null || value === undefined) return '∅'
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

function CandidateEvents({ events }: { events: TimelineEvent[] }) {
  const [open, setOpen] = useState(false)
  if (events.length === 0) return null
  return (
    <span className="inline-flex flex-col">
      <button
        onClick={() => setOpen((o) => !o)}
        title="CloudTrail events touching this resource in the compared window — candidate matches by name and time, not proof"
        className="rounded border border-line px-1.5 py-0.5 font-mono text-2xs text-lo transition-colors duration-150 hover:border-accent hover:text-hi"
      >
        {events.length} candidate event{events.length > 1 ? 's' : ''}
      </button>
      {open && (
        <span className="mt-1 flex flex-col gap-0.5 rounded border border-line/60 bg-ink-0 p-1.5">
          {events.slice(0, 5).map((e) => (
            <span key={e.event_id} className="font-mono text-2xs text-lo">
              {utcTime(e.event_time)} · <span className="text-hi">{e.event_name}</span> ·{' '}
              {e.username}
              {e.atlas_plan_prefix && (
                <span className="ml-1 rounded bg-accent/15 px-1 text-accent">ATLAS</span>
              )}
            </span>
          ))}
          <span className="text-2xs text-lo italic">
            candidate matches (name + time heuristic)
          </span>
        </span>
      )}
    </span>
  )
}

function NodeRow({
  mark,
  markClass,
  node,
  events,
  onOpenNode,
}: {
  mark: string
  markClass: string
  node: Node
  events: TimelineEvent[]
  onOpenNode: (id: string) => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-line/50 px-3 py-2 first:border-t-0">
      <span className={`w-3 shrink-0 text-center font-mono text-sm ${markClass}`}>{mark}</span>
      <button
        onClick={() => onOpenNode(node.id)}
        title={node.id}
        className="inline-flex max-w-full items-center gap-1.5 rounded border border-line bg-ink-2 px-2 py-0.5 text-sm text-hi transition-colors duration-150 hover:border-accent"
      >
        <span className="truncate">{node.name || node.id}</span>
        <span className="shrink-0 font-mono text-2xs text-lo">{node.resource_type}</span>
      </button>
      <CandidateEvents events={events} />
    </div>
  )
}

function ChangedNodeRow({
  change,
  events,
  onOpenNode,
}: {
  change: NodeChange
  events: TimelineEvent[]
  onOpenNode: (id: string) => void
}) {
  const shown = change.changes.slice(0, 4)
  return (
    <div className="flex flex-col gap-1 border-t border-line/50 px-3 py-2 first:border-t-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-3 shrink-0 text-center font-mono text-sm text-lo">~</span>
        <button
          onClick={() => onOpenNode(change.node_id)}
          title={change.node_id}
          className="inline-flex max-w-full items-center gap-1.5 rounded border border-line bg-ink-2 px-2 py-0.5 text-sm text-hi transition-colors duration-150 hover:border-accent"
        >
          <span className="truncate">{change.name || change.node_id}</span>
          <span className="shrink-0 font-mono text-2xs text-lo">{change.resource_type}</span>
        </button>
        <CandidateEvents events={events} />
      </div>
      <div className="ml-5 flex flex-col gap-0.5">
        {shown.map((c) => (
          <p key={c.path} className="font-mono text-xs break-all text-lo">
            {c.path}: <span className="text-lo/80">{fmt(c.before)}</span>
            <span className="mx-1 text-lo">→</span>
            <span className="text-accent">{fmt(c.after)}</span>
          </p>
        ))}
        {change.changes.length > shown.length && (
          <p className="font-mono text-2xs text-lo">
            +{change.changes.length - shown.length} more changes
          </p>
        )}
      </div>
    </div>
  )
}

function EdgeRow({
  edge,
  events,
  onOpenNode,
}: {
  edge: EdgeChange
  events: TimelineEvent[]
  onOpenNode: (id: string) => void
}) {
  const mark = edge.change === 'added' ? '+' : edge.change === 'removed' ? '-' : '~'
  const markClass =
    edge.change === 'added' ? 'text-ok' : edge.change === 'removed' ? 'text-danger' : 'text-lo'
  const stateBefore = edge.properties_before?.state
  const stateAfter = edge.properties_after?.state
  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-line/50 px-3 py-2 first:border-t-0">
      <span className={`w-3 shrink-0 text-center font-mono text-sm ${markClass}`}>{mark}</span>
      <span className="font-mono text-2xs tracking-wide text-lo">{edge.relation}</span>
      <button
        onClick={() => onOpenNode(edge.source_id)}
        title={edge.source_id}
        className="max-w-44 truncate rounded border border-line bg-ink-2 px-1.5 py-0.5 text-xs text-hi transition-colors duration-150 hover:border-accent"
      >
        {edge.source_name || edge.source_id}
      </button>
      <span className="text-xs text-lo">→</span>
      <button
        onClick={() => onOpenNode(edge.target_id)}
        title={edge.target_id}
        className="max-w-44 truncate rounded border border-line bg-ink-2 px-1.5 py-0.5 text-xs text-hi transition-colors duration-150 hover:border-accent"
      >
        {edge.target_name || edge.target_id}
      </button>
      {edge.change === 'modified' && stateBefore !== stateAfter && (
        <span className="font-mono text-xs text-lo">
          {fmt(stateBefore)} <span className="mx-0.5">→</span>{' '}
          <span className={stateAfter === 'blackhole' ? 'text-danger' : 'text-accent'}>
            {fmt(stateAfter)}
          </span>
        </span>
      )}
      <CandidateEvents events={events.slice(0, 8)} />
    </div>
  )
}

interface SectionEntry {
  key: string
  el: React.ReactNode
}

function Section({
  significance,
  entries,
  defaultOpen,
}: {
  significance: Significance
  entries: SectionEntry[]
  defaultOpen: boolean
}) {
  const [open, setOpen] = useState(defaultOpen)
  if (entries.length === 0) return null
  return (
    <div className="overflow-hidden rounded-lg border border-line">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 bg-ink-1 px-3 py-2 text-left transition-colors duration-150 hover:bg-ink-2"
      >
        <ChevronRight
          size={13}
          className={`shrink-0 text-lo transition-transform duration-150 ${open ? 'rotate-90' : ''}`}
        />
        <span
          className={`h-2 w-2 shrink-0 rounded-full ${SIGNIFICANCE_DOT[significance]}`}
          aria-hidden
        />
        <span className="text-sm font-medium text-hi">{SIGNIFICANCE_LABEL[significance]}</span>
        <span className="font-mono text-2xs text-lo">{entries.length}</span>
      </button>
      {open && <div className="bg-ink-0/40">{entries.map((e) => e.el)}</div>}
    </div>
  )
}

export function DiffView({
  diff,
  isPending,
  error,
  onRetry,
  eventsByNode,
  onOpenNode,
  includeNoise,
  onToggleNoise,
}: DiffViewProps) {
  if (isPending) {
    return (
      <div className="flex flex-col gap-2">
        <Skeleton className="h-10 w-full bg-ink-2" />
        <Skeleton className="h-24 w-full bg-ink-2" />
      </div>
    )
  }
  if (error) return <ErrorPanel message={error.message} onRetry={onRetry} />
  if (!diff) return null

  const ev = (id: string) => eventsByNode.get(id) ?? []
  const delta = diff.exposure_delta

  // bucket every change under its significance, preserving backend order
  const buckets = new Map<Significance, SectionEntry[]>()
  const push = (s: Significance, entry: SectionEntry) => {
    const bucket = buckets.get(s) ?? []
    bucket.push(entry)
    buckets.set(s, bucket)
  }
  for (const n of diff.added_nodes)
    push('structural', {
      key: `n+${n.id}`,
      el: (
        <NodeRow key={`n+${n.id}`} mark="+" markClass="text-ok" node={n} events={ev(n.id)}
          onOpenNode={onOpenNode} />
      ),
    })
  for (const n of diff.removed_nodes)
    push('structural', {
      key: `n-${n.id}`,
      el: (
        <NodeRow key={`n-${n.id}`} mark="-" markClass="text-danger" node={n} events={ev(n.id)}
          onOpenNode={onOpenNode} />
      ),
    })
  for (const c of diff.changed_nodes)
    push(c.significance, {
      key: `n~${c.node_id}`,
      el: (
        <ChangedNodeRow key={`n~${c.node_id}`} change={c} events={ev(c.node_id)}
          onOpenNode={onOpenNode} />
      ),
    })
  for (const list of [diff.added_edges, diff.removed_edges, diff.modified_edges])
    for (const e of list) {
      const merged = [
        ...new Map(
          [...ev(e.source_id), ...ev(e.target_id)].map((event) => [event.event_id, event]),
        ).values(),
      ]
      push(e.significance, {
        key: `e${e.change}${e.edge_id}`,
        el: (
          <EdgeRow key={`e${e.change}${e.edge_id}`} edge={e} events={merged}
            onOpenNode={onOpenNode} />
        ),
      })
    }

  const empty =
    diff.summary.total_changes === 0 &&
    delta.newly_exposed.length === 0 &&
    delta.no_longer_exposed.length === 0

  return (
    <div className="flex flex-col gap-3">
      {diff.warnings.map((w) => (
        <p key={w} className="rounded border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
          {w}
        </p>
      ))}

      {delta.newly_exposed.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-danger/50">
          <p className="bg-danger/10 px-3 py-1.5 font-mono text-2xs tracking-wide text-danger uppercase">
            Newly exposed to the internet
          </p>
          {delta.newly_exposed.map((r) => (
            <div
              key={r.node_id}
              className="flex flex-wrap items-center gap-2 border-t border-line/50 px-3 py-2"
            >
              <Badge mono title={r.severity}>
                {r.severity}
              </Badge>
              <button
                onClick={() => onOpenNode(r.node_id)}
                className="rounded border border-line bg-ink-2 px-2 py-0.5 text-sm text-hi transition-colors duration-150 hover:border-accent"
              >
                {r.name}
              </button>
              <span className="font-mono text-xs text-lo">{r.path.join(' → ')}</span>
              <CandidateEvents events={ev(r.node_id)} />
            </div>
          ))}
        </div>
      )}
      {delta.no_longer_exposed.length > 0 && (
        <p className="rounded border border-ok/40 bg-ok/10 px-3 py-2 text-xs text-ok">
          No longer exposed: {delta.no_longer_exposed.map((r) => r.name).join(', ')}
        </p>
      )}

      {empty ? (
        <div className="rounded-lg border border-line">
          <EmptyState
            icon={ScanSearch}
            title="Nothing changed between these two collections"
            message="Every resource, relation, and exposure is identical across the two snapshots — a genuinely good answer."
          />
        </div>
      ) : (
        SIGNIFICANCE_ORDER.map((s) => (
          <Section
            key={s}
            significance={s}
            entries={buckets.get(s) ?? []}
            defaultOpen={s !== 'cosmetic'}
          />
        ))
      )}

      {(diff.ignored_paths_applied.length > 0 || includeNoise) && (
        <p className="font-mono text-2xs text-lo">
          {includeNoise ? (
            <>noise filter off — showing AWS bookkeeping motion. </>
          ) : (
            <>
              noise filtered: {diff.ignored_paths_applied.join(', ')}
              {'. '}
            </>
          )}
          <button
            onClick={() => onToggleNoise(!includeNoise)}
            className="underline decoration-dotted transition-colors duration-150 hover:text-hi"
          >
            {includeNoise ? 'hide noise' : 'show noise'}
          </button>
        </p>
      )}
    </div>
  )
}
