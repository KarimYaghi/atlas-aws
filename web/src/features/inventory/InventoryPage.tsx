import { Radar } from 'lucide-react'
import { useState } from 'react'
import { useParams } from 'react-router'

import { useResources, useSummary } from '../../api/queries'
import { ErrorPanel } from '../../components/ErrorPanel'
import { EmptyState } from '../../components/EmptyState'
import { Skeleton } from '../../components/Skeleton'
import { utcTime } from '../../lib/format'
import { ResourceDrawer } from '../resource/ResourceDrawer'
import { FilterBar } from './FilterBar'
import { ResourceTable } from './ResourceTable'
import { ServiceRail } from './ServiceRail'
import { TagsView } from './TagsView'
import { useInventoryParams } from './useInventoryParams'

type InventoryView = 'resources' | 'tags'

export function InventoryPage() {
  const { alias } = useParams()
  const { filters, nodeId, setFilters, setPage, openNode } = useInventoryParams()
  // Phase 6: tag compliance is a secondary view here — the nav is full
  const [view, setView] = useState<InventoryView>('resources')

  const summaryQ = useSummary(alias)
  const collected = summaryQ.data ? summaryQ.data.last_run !== null : undefined
  const resourcesQ = useResources(alias, filters, {
    enabled: collected === true && view === 'resources',
  })

  const lastRun = summaryQ.data?.last_run
  const eyebrow = lastRun
    ? `${lastRun.stats.nodes ?? 0} nodes · ${lastRun.stats.edges ?? 0} edges · run ${utcTime(
        lastRun.finished_at ?? lastRun.started_at,
      )}`
    : null

  return (
    <div className="flex h-full min-h-0">
      <ServiceRail
        summary={summaryQ.data}
        selected={filters.service}
        onSelect={(service) => setFilters({ service, type: null })}
      />

      <section className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pt-4 pb-3">
        <header className="flex items-end justify-between gap-3">
          <div className="flex flex-col gap-0.5">
            {eyebrow ? (
              <p className="eyebrow font-mono">{eyebrow}</p>
            ) : (
              <Skeleton className="h-4 w-56" />
            )}
            <h1 className="font-display text-2xl font-medium text-hi">Inventory</h1>
          </div>
          <div
            className="flex overflow-hidden rounded border border-line"
            role="group"
            aria-label="Inventory view"
          >
            {(['resources', 'tags'] as const).map((v) => (
              <button
                key={v}
                onClick={() => setView(v)}
                className={`px-2.5 py-1 font-mono text-xs capitalize transition-colors duration-150 ${
                  view === v ? 'bg-ink-2 text-hi' : 'text-lo hover:bg-ink-2 hover:text-hi'
                }`}
              >
                {v}
              </button>
            ))}
          </div>
        </header>

        {summaryQ.error ? (
          <ErrorPanel message={summaryQ.error.message} onRetry={() => void summaryQ.refetch()} />
        ) : collected === false ? (
          <EmptyState
            icon={Radar}
            title="No collection yet"
            message="Run a collection from the sidebar to map this account's infrastructure."
          />
        ) : view === 'tags' ? (
          alias && <TagsView alias={alias} onOpenNode={openNode} />
        ) : (
          <>
            <FilterBar
              summary={summaryQ.data}
              filters={filters}
              items={resourcesQ.data?.items ?? []}
              onChange={setFilters}
            />
            <ResourceTable
              data={resourcesQ.data}
              isPending={resourcesQ.isPending}
              isStale={resourcesQ.isPlaceholderData}
              error={resourcesQ.error}
              onRetry={() => void resourcesQ.refetch()}
              page={filters.page}
              onPage={setPage}
              activeNodeId={nodeId}
              onOpen={openNode}
            />
          </>
        )}
      </section>

      {alias && nodeId && (
        <ResourceDrawer
          alias={alias}
          nodeId={nodeId}
          onClose={() => openNode(null)}
          onNavigate={openNode}
        />
      )}
    </div>
  )
}
