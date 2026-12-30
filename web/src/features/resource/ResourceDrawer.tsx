import { ChevronRight, Crosshair, MessageSquareText, X } from 'lucide-react'
import { useEffect, useState } from 'react'

import { useResource, useTimeline } from '../../api/queries'
import type { NodeDetail, RelatedEdge, RelationType } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { Button } from '../../components/Button'
import { CopyableMono } from '../../components/CopyableMono'
import { useAskAtlasController } from '../ai/askAtlas'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { StatusDot } from '../../components/StatusDot'
import { utcStamp } from '../../lib/format'
import { JsonView } from './JsonView'

const OUTBOUND_LABEL: Record<RelationType, string> = {
  CONTAINS: 'contains',
  IN_SUBNET: 'in subnet',
  MEMBER_OF: 'member of',
  SECURED_BY: 'secured by',
  ALLOWS: 'allows',
  TARGETS: 'targets',
  ATTACHED_TO: 'attached to',
  ROUTES_TO: 'routes to',
  ASSOCIATED_WITH: 'associated with',
  USES_ROLE: 'uses role',
  LAUNCHED_FROM: 'launched from',
  SNAPSHOT_OF: 'snapshot of',
  PEERED_WITH: 'peered with',
  ENDPOINT_FOR: 'endpoint for',
}

const INBOUND_LABEL: Record<RelationType, string> = {
  CONTAINS: 'in',
  IN_SUBNET: 'hosts',
  MEMBER_OF: 'has member',
  SECURED_BY: 'secures',
  ALLOWS: 'allowed by',
  TARGETS: 'targeted by',
  ATTACHED_TO: 'has attached',
  ROUTES_TO: 'routed from',
  ASSOCIATED_WITH: 'associated with',
  USES_ROLE: 'used by',
  LAUNCHED_FROM: 'launched',
  SNAPSHOT_OF: 'has snapshot',
  PEERED_WITH: 'peered with',
  ENDPOINT_FOR: 'has endpoint',
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="eyebrow mb-2">{children}</h3>
}

function PeerChip({ edge, onNavigate }: { edge: RelatedEdge; onNavigate: (id: string) => void }) {
  if (!edge.peer) {
    return (
      <span
        title="Referenced but not collected"
        className="inline-flex max-w-full items-center rounded border border-line border-dashed px-2 py-1 font-mono text-xs text-lo"
      >
        <span className="truncate">{edge.peer_id}</span>
      </span>
    )
  }
  return (
    <button
      onClick={() => onNavigate(edge.peer_id)}
      title={edge.peer_id}
      className="inline-flex max-w-full items-center gap-1.5 rounded border border-line bg-ink-2 px-2 py-1 text-sm text-hi transition-colors duration-150 ease-out hover:border-accent"
    >
      <AwsIcon
        type={edge.peer.resource_type}
        name={edge.peer.name}
        family="resource"
        size="sm"
      />
      <StatusDot state={edge.peer.state} showLabel={false} />
      <span className="truncate">{edge.peer.name || edge.peer.id}</span>
      <span className="shrink-0 font-mono text-2xs text-lo">{edge.peer.resource_type}</span>
    </button>
  )
}

function RelationGroups({
  edges,
  labels,
  onNavigate,
}: {
  edges: RelatedEdge[]
  labels: Record<RelationType, string>
  onNavigate: (id: string) => void
}) {
  const groups = new Map<RelationType, RelatedEdge[]>()
  for (const edge of edges) {
    const bucket = groups.get(edge.relation) ?? []
    bucket.push(edge)
    groups.set(edge.relation, bucket)
  }
  return (
    <>
      {[...groups.entries()].map(([relation, group]) => (
        <div key={relation} className="mb-3 last:mb-0">
          <p className="mb-1.5 font-mono text-2xs tracking-[0.08em] text-lo">{labels[relation]}</p>
          <div className="flex flex-wrap gap-1.5">
            {group.map((edge, i) => (
              <PeerChip key={`${edge.peer_id}-${i}`} edge={edge} onNavigate={onNavigate} />
            ))}
          </div>
        </div>
      ))}
    </>
  )
}

/** Phase 6 (spec Section 4): the last CloudTrail events touching this node —
 *  "when did this instance's SG change and who did it" in one click. Lazy:
 *  the lookup only fires when the section is opened. Matches are candidates
 *  (name heuristic), and the section says so. */
function ChangesSection({ alias, nodeId }: { alias: string; nodeId: string }) {
  const [open, setOpen] = useState(false)
  const timelineQ = useTimeline(
    alias,
    { since: '7d', resourceId: nodeId, limit: 10 },
    { enabled: open },
  )
  return (
    <section aria-label="Changes">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="eyebrow flex items-center gap-1 rounded transition-colors duration-150 hover:text-hi"
      >
        <ChevronRight
          size={12}
          className={`transition-transform duration-150 ${open ? 'rotate-90' : ''}`}
        />
        Changes · CloudTrail 7d
      </button>
      {open && (
        <div className="mt-2 flex flex-col gap-1.5">
          {timelineQ.isPending && <Skeleton className="h-12 w-full bg-ink-2" />}
          {timelineQ.error && (
            <ErrorPanel
              message={timelineQ.error.message}
              onRetry={() => void timelineQ.refetch()}
            />
          )}
          {timelineQ.data && timelineQ.data.events.length === 0 && (
            <p className="text-sm text-lo">
              No write events matched this resource in the last 7 days.
            </p>
          )}
          {timelineQ.data?.events.map((event) => (
            <div key={event.event_id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <span className="font-mono text-2xs whitespace-nowrap text-lo">
                {utcStamp(event.event_time)}
              </span>
              <span className="text-xs font-medium text-hi">{event.event_name}</span>
              <span className="font-mono text-2xs text-lo" title={event.user_arn}>
                {event.username}
              </span>
              {event.atlas_plan_prefix && (
                <span
                  title={`Change made by ATLAS — enablement plan ${event.atlas_plan_prefix}`}
                  className="rounded bg-accent/15 px-1 font-mono text-2xs text-accent"
                >
                  ATLAS
                </span>
              )}
              {event.error_code && (
                <span className="rounded border border-danger/40 px-1 font-mono text-2xs text-danger">
                  {event.error_code}
                </span>
              )}
            </div>
          ))}
          {timelineQ.data && timelineQ.data.events.length > 0 && (
            <p className="font-mono text-2xs text-lo italic">
              candidate matches by resource name — heuristic, not proof
            </p>
          )}
        </div>
      )}
    </section>
  )
}

function DrawerBody({
  alias,
  detail,
  onNavigate,
  onCheckPath,
}: {
  alias: string
  detail: NodeDetail
  onNavigate: (id: string) => void
  onCheckPath?: (id: string) => void
}) {
  const [rawOpen, setRawOpen] = useState(false)
  const ask = useAskAtlasController()
  const { node, outbound, inbound } = detail
  const tags = Object.entries(node.tags)

  return (
    <div className="flex flex-col gap-6 p-5">
      <header className="flex flex-col gap-1.5">
        <p className="eyebrow font-mono">
          {node.service}:{node.resource_type} · {node.region}
        </p>
        <div className="flex items-start gap-2.5">
          <AwsIcon
            type={node.resource_type}
            name={node.name}
            family="resource"
            size="lg"
            className="mt-0.5"
          />
          <h2 className="font-display text-lg font-medium break-words text-hi">
            {node.name || node.id}
          </h2>
        </div>
        <StatusDot state={node.state} />
        <CopyableMono value={node.arn ?? node.id} />
        <div className="mt-1 flex flex-wrap gap-2">
          {onCheckPath && (
            <Button size="sm" variant="outline" onClick={() => onCheckPath(node.id)}>
              <Crosshair size={13} />
              Check path from here
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              ask.open(
                `Tell me about ${node.name || node.id} (${node.id}) — what is it, what does it ` +
                  `connect to, and anything notable?`,
              )
            }
          >
            <MessageSquareText size={13} />
            Ask ATLAS about this
          </Button>
        </div>
      </header>

      <section aria-label="Relations">
        <SectionTitle>Relations</SectionTitle>
        {outbound.length === 0 && inbound.length === 0 ? (
          <p className="text-sm text-lo">No edges in the latest collection.</p>
        ) : (
          <>
            <RelationGroups edges={outbound} labels={OUTBOUND_LABEL} onNavigate={onNavigate} />
            {inbound.length > 0 && outbound.length > 0 && (
              <div className="my-3 border-t border-line/50" />
            )}
            <RelationGroups edges={inbound} labels={INBOUND_LABEL} onNavigate={onNavigate} />
          </>
        )}
      </section>

      <section aria-label="Tags">
        <SectionTitle>Tags</SectionTitle>
        {tags.length === 0 ? (
          <p className="text-sm text-lo">No tags.</p>
        ) : (
          <table className="w-full text-xs">
            <tbody>
              {tags.map(([key, value]) => (
                <tr key={key} className="border-b border-line/50 last:border-b-0">
                  <td className="py-1.5 pr-3 align-top font-mono break-all text-lo">{key}</td>
                  <td className="py-1.5 font-mono break-all text-hi">{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <ChangesSection alias={alias} nodeId={node.id} />

      <section aria-label="Raw properties">
        <button
          onClick={() => setRawOpen((o) => !o)}
          aria-expanded={rawOpen}
          className="eyebrow flex items-center gap-1 rounded transition-colors duration-150 hover:text-hi"
        >
          <ChevronRight
            size={12}
            className={`transition-transform duration-150 ${rawOpen ? 'rotate-90' : ''}`}
          />
          Raw properties
        </button>
        {rawOpen && (
          <div className="mt-2 overflow-x-auto rounded-md border border-line bg-ink-0 p-3 font-mono text-xs leading-relaxed">
            <JsonView value={node.properties} />
          </div>
        )}
      </section>
    </div>
  )
}

interface ResourceDrawerProps {
  alias: string
  nodeId: string
  onClose: () => void
  onNavigate: (id: string) => void
  /** topology only: jump into path-check mode seeded from this node */
  onCheckPath?: (id: string) => void
}

export function ResourceDrawer({
  alias,
  nodeId,
  onClose,
  onNavigate,
  onCheckPath,
}: ResourceDrawerProps) {
  const { data, isPending, error, refetch } = useResource(alias, nodeId)

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <aside
      aria-label="Resource detail"
      className="drawer-in relative flex w-[440px] shrink-0 flex-col overflow-y-auto border-l border-line bg-ink-1"
    >
      <button
        aria-label="Close detail"
        onClick={onClose}
        className="absolute top-4 right-4 z-10 rounded p-1 text-lo transition-colors duration-150 hover:text-hi"
      >
        <X size={16} />
      </button>

      {isPending && (
        <div className="flex flex-col gap-3 p-5">
          <Skeleton className="h-4 w-40 bg-ink-2" />
          <Skeleton className="h-6 w-56 bg-ink-2" />
          <Skeleton className="h-4 w-72 bg-ink-2" />
          <Skeleton className="mt-4 h-24 bg-ink-2" />
          <Skeleton className="h-24 bg-ink-2" />
        </div>
      )}

      {error && (
        <div className="p-5 pt-14">
          <ErrorPanel message={error.message} onRetry={() => void refetch()} />
        </div>
      )}

      {data && (
        <DrawerBody
          key={nodeId}
          alias={alias}
          detail={data}
          onNavigate={onNavigate}
          onCheckPath={onCheckPath}
        />
      )}
    </aside>
  )
}
