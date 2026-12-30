/**
 * Topology page (spec Section 4): compound graph canvas with Network/Exposure
 * overlays, path-check mode wired to the reachability endpoint, and the shared
 * resource drawer with a "Check path from here" action.
 */

import { Radar, Waypoints } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useParams } from 'react-router'

import {
  useExposure,
  useGraph,
  useReachabilityCheck,
  useReachabilityVerify,
  useSummary,
} from '../../api/queries'
import type { Protocol, ReachabilityVerdict } from '../../api/types'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { ResourceDrawer } from '../resource/ResourceDrawer'
import { exportDrawio } from './exportDrawio'
import type { ExportMeta } from './exportMeta'
import { exportPng } from './exportPng'
import { buildGraph } from './graph'
import { applyOverlay, type Overlay } from './overlays'
import { PathCheckPanel } from './PathCheckPanel'
import { TopologyCanvas } from './TopologyCanvas'
import { TopologyToolbar } from './TopologyToolbar'
import { useLayout } from './useLayout'
import { usePrefersReducedMotion } from './usePrefersReducedMotion'

export function TopologyPage() {
  const { alias } = useParams()
  const reducedMotion = usePrefersReducedMotion()

  const summaryQ = useSummary(alias)
  const collected = summaryQ.data ? summaryQ.data.last_run !== null : undefined
  const graphQ = useGraph(alias, { enabled: collected === true })

  const [overlay, setOverlay] = useState<Overlay>('network')
  const exposureQ = useExposure(alias, { enabled: collected === true && overlay === 'exposure' })

  const [drawerId, setDrawerId] = useState<string | null>(null)
  const [pathMode, setPathMode] = useState(false)
  const [source, setSource] = useState<string | null>(null)
  const [dest, setDest] = useState<string | null>(null)
  const [protocol, setProtocol] = useState<Protocol>('tcp')
  const [port, setPort] = useState('443')
  const [verdict, setVerdict] = useState<ReachabilityVerdict | null>(null)

  const check = useReachabilityCheck(alias)
  const verify = useReachabilityVerify(alias)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)

  const built = useMemo(() => (graphQ.data ? buildGraph(graphQ.data) : undefined), [graphQ.data])
  const layout = useLayout(built)

  // Phase 6 export title block: account, collection timestamp, counts, region
  const exportMeta = useMemo((): ExportMeta | null => {
    if (!alias || !graphQ.data) return null
    return {
      alias,
      accountId: graphQ.data.nodes[0]?.account_id ?? '',
      collectedAt:
        summaryQ.data?.last_run?.finished_at ?? summaryQ.data?.last_run?.started_at ?? '',
      nodeCount: graphQ.data.nodes.length,
      edgeCount: graphQ.data.edges.length,
      regions: Object.keys(summaryQ.data?.by_region ?? {}).filter((r) => r !== 'global'),
    }
  }, [alias, graphQ.data, summaryQ.data])

  async function runExport(kind: 'png' | 'drawio') {
    if (!exportMeta) return
    setExporting(true)
    setExportError(null)
    try {
      if (kind === 'png') await exportPng(exportMeta)
      else await exportDrawio(layout.nodes, layout.edges, exportMeta)
    } catch (err) {
      setExportError(err instanceof Error ? err.message : String(err))
    } finally {
      setExporting(false)
    }
  }
  const labelOf = (id: string | null) =>
    id ? (built?.nodes.find((n) => n.id === id)?.data.label ?? id) : null

  const overlaid = useMemo(
    () =>
      applyOverlay({
        nodes: layout.nodes,
        edges: layout.edges,
        overlay,
        exposure: exposureQ.data,
        verdict,
        reducedMotion,
      }),
    [layout.nodes, layout.edges, overlay, exposureQ.data, verdict, reducedMotion],
  )

  function onNodeClick(id: string) {
    if (!pathMode) {
      setDrawerId(id)
      return
    }
    if (!source) setSource(id)
    else if (!dest && id !== source) setDest(id)
    else setSource(id)
  }

  function startPath(from?: string) {
    setPathMode(true)
    setVerdict(null)
    setSource(from ?? null)
    setDest(null)
    setDrawerId(null)
  }

  function cancelPath() {
    setPathMode(false)
    setSource(null)
    setDest(null)
    setVerdict(null)
  }

  function run() {
    if (!source || !dest) return
    const query = {
      source_id: source,
      destination_id: dest,
      protocol,
      port: protocol === 'icmp' ? null : Number(port),
    }
    check.mutate(query, { onSuccess: setVerdict })
  }

  function runVerify() {
    if (!verdict) return
    verify.mutate(
      {
        source_id: verdict.source.id,
        destination_id: verdict.destination.id,
        protocol: verdict.protocol as Protocol,
        port: verdict.port,
      },
      { onSuccess: setVerdict },
    )
  }

  if (collected === false) {
    return (
      <div className="p-5">
        <EmptyState
          icon={Radar}
          title="No collection yet"
          message="Run a collection from the sidebar to map this account's topology."
        />
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0">
      <section className="relative flex min-w-0 flex-1 flex-col">
        <TopologyToolbar
          overlay={overlay}
          onOverlay={setOverlay}
          pathMode={pathMode}
          onStartPath={() => startPath()}
          onCancelPath={cancelPath}
          source={source}
          dest={dest}
          sourceLabel={labelOf(source)}
          destLabel={labelOf(dest)}
          protocol={protocol}
          port={port}
          onProtocol={setProtocol}
          onPort={setPort}
          onRun={run}
          running={check.isPending}
          onExportPng={() => void runExport('png')}
          onExportDrawio={() => void runExport('drawio')}
          exporting={exporting}
          canExport={!!exportMeta && layout.nodes.length > 0 && !layout.loading}
        />

        <div className="min-h-0 flex-1">
          {graphQ.error ? (
            <div className="p-5 pt-16">
              <ErrorPanel message={graphQ.error.message} onRetry={() => void graphQ.refetch()} />
            </div>
          ) : built && built.nodes.length === 0 ? (
            <div className="p-5 pt-16">
              <EmptyState
                icon={Waypoints}
                title="Nothing to place"
                message="No VPC-bound resources were found in this collection."
              />
            </div>
          ) : (
            <TopologyCanvas
              nodes={overlaid.nodes}
              edges={overlaid.edges}
              reducedMotion={reducedMotion}
              onNodeClick={onNodeClick}
              onPaneClick={() => !pathMode && setDrawerId(null)}
              selectedId={drawerId ?? source ?? null}
            />
          )}
        </div>

        {check.error && (
          <p className="border-t border-line bg-ink-1 px-4 py-2 text-xs text-danger">
            {check.error.message}
          </p>
        )}
        {exportError && (
          <p className="border-t border-line bg-ink-1 px-4 py-2 text-xs text-danger">
            export failed: {exportError}
          </p>
        )}

        {verdict && (
          <PathCheckPanel
            verdict={verdict}
            onClose={() => setVerdict(null)}
            onVerify={runVerify}
            verifying={verify.isPending}
            verifyError={verify.error?.message ?? null}
          />
        )}
      </section>

      {alias && drawerId && (
        <ResourceDrawer
          alias={alias}
          nodeId={drawerId}
          onClose={() => setDrawerId(null)}
          onNavigate={setDrawerId}
          onCheckPath={(id) => startPath(id)}
        />
      )}
    </div>
  )
}
