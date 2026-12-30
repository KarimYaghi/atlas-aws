/** Advisor tab (spec Section 3): recommendation cards per lens with severity,
 *  monthly estimate, expandable rationale, resource chips, and a copyable CLI. */

import { ChevronRight, Compass, Loader2, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useParams } from 'react-router'

import { useAdvise, useRecommendations, useSummary } from '../../api/queries'
import type { AdvisorLens, Recommendation, Severity } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { typeFromId } from '../../lib/awsIcons'
import { Button } from '../../components/Button'
import { CopyableMono } from '../../components/CopyableMono'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { ResourceDrawer } from '../resource/ResourceDrawer'

const LENSES: { key: AdvisorLens; label: string }[] = [
  { key: 'cost', label: 'Cost' },
  { key: 'optimization', label: 'Optimization' },
  { key: 'cleansing', label: 'Cleansing' },
]

const SEV_STYLE: Record<Severity, string> = {
  high: 'border-danger text-danger',
  medium: 'border-warn text-warn',
  low: 'border-line text-lo',
}

function Card({ rec, onOpen }: { rec: Recommendation; onOpen: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded-lg border border-line bg-ink-1 p-4">
      <div className="flex items-start gap-3">
        <span
          className={`mt-0.5 shrink-0 rounded border px-1.5 py-0.5 font-mono text-2xs uppercase ${SEV_STYLE[rec.severity]}`}
        >
          {rec.severity}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium text-hi">{rec.title}</h3>
          <p className="font-mono text-2xs text-lo">{rec.category}</p>
        </div>
        {rec.monthly_estimate_usd != null && (
          <span className="shrink-0 text-right">
            <span className="font-display text-base text-hi">
              ${rec.monthly_estimate_usd.toLocaleString(undefined, { maximumFractionDigits: 2 })}
            </span>
            <span className="block text-2xs text-lo">/mo{rec.estimate ? ' est.' : ''}</span>
          </span>
        )}
      </div>

      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="eyebrow mt-3 flex items-center gap-1 rounded transition-colors hover:text-hi"
      >
        <ChevronRight size={12} className={`transition-transform ${open ? 'rotate-90' : ''}`} />
        Why
      </button>
      {open && <p className="mt-1.5 text-xs leading-relaxed text-lo">{rec.rationale}</p>}

      {rec.resource_ids.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {rec.resource_ids.map((id) => {
            const type = typeFromId(id)
            return (
              <button
                key={id}
                onClick={() => onOpen(id)}
                title={id}
                className="flex max-w-full items-center gap-1.5 rounded border border-line bg-ink-2 px-2 py-1 font-mono text-2xs text-hi transition-colors hover:border-accent"
              >
                {type && <AwsIcon type={type} family="resource" size="sm" />}
                <span className="truncate">{id.split('/').pop()}</span>
              </button>
            )
          })}
        </div>
      )}

      {rec.action_cli && (
        <div className="mt-3 rounded-md border border-line bg-ink-0 p-2.5">
          <CopyableMono value={rec.action_cli} />
        </div>
      )}
    </div>
  )
}

export function AdvisorPage() {
  const { alias } = useParams()
  const summaryQ = useSummary(alias)
  const collected = summaryQ.data ? summaryQ.data.last_run !== null : undefined
  const recsQ = useRecommendations(alias, { enabled: collected === true })
  const advise = useAdvise(alias)
  const [lens, setLens] = useState<AdvisorLens | 'all'>('all')
  const [drawerId, setDrawerId] = useState<string | null>(null)

  const recs = useMemo(() => recsQ.data?.recommendations ?? [], [recsQ.data])
  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const r of recs) c[r.lens] = (c[r.lens] ?? 0) + 1
    return c
  }, [recs])
  const shown = lens === 'all' ? recs : recs.filter((r) => r.lens === lens)

  if (collected === false) {
    return (
      <div className="p-5">
        <EmptyState
          icon={Compass}
          title="No collection yet"
          message="Run a collection first, then Advisor can analyze this account."
        />
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0">
      <section className="flex min-w-0 flex-1 flex-col gap-3 px-5 pt-4 pb-3">
        <header className="flex items-center gap-3">
          <div className="flex flex-col gap-0.5">
            <p className="eyebrow font-mono">
              {recs.length} recommendation{recs.length === 1 ? '' : 's'}
            </p>
            <h1 className="font-display text-2xl font-medium text-hi">Advisor</h1>
          </div>
          <Button
            className="ml-auto"
            variant="primary"
            onClick={() => advise.mutate()}
            disabled={advise.isPending}
          >
            {advise.isPending ? (
              <Loader2 size={14} className="animate-spin" />
            ) : (
              <Sparkles size={14} />
            )}
            {advise.isPending ? 'Analyzing…' : 'Run analysis'}
          </Button>
        </header>

        <div className="flex gap-1">
          {(['all', ...LENSES.map((l) => l.key)] as const).map((key) => {
            const label = key === 'all' ? 'All' : LENSES.find((l) => l.key === key)!.label
            const n = key === 'all' ? recs.length : (counts[key] ?? 0)
            return (
              <button
                key={key}
                onClick={() => setLens(key)}
                className={`flex items-center gap-1.5 rounded px-2.5 py-1 text-xs transition-colors ${
                  lens === key ? 'bg-ink-2 text-hi' : 'text-lo hover:text-hi'
                }`}
              >
                {label}
                <span className="font-mono text-2xs text-lo">{n}</span>
              </button>
            )
          })}
        </div>

        {advise.error && <ErrorPanel message={advise.error.message} />}

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
          {recsQ.isPending ? (
            <>
              <Skeleton className="h-28 bg-ink-1" />
              <Skeleton className="h-28 bg-ink-1" />
            </>
          ) : shown.length === 0 ? (
            <EmptyState
              icon={Sparkles}
              title={recs.length === 0 ? 'No recommendations yet' : 'Nothing in this lens'}
              message={
                recs.length === 0
                  ? 'Run an analysis to surface cost, optimization, and cleansing findings.'
                  : 'Try another lens.'
              }
            />
          ) : (
            shown.map((rec, i) => <Card key={i} rec={rec} onOpen={setDrawerId} />)
          )}
        </div>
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
