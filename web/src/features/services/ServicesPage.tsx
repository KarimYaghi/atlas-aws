/** Services tab (Phase 5, read-only half): service × region matrix with
 *  severity-driven status dots, and a detail panel with assessment, cost
 *  honesty, dependencies, and the (always-reasoned) enablement action.
 *  Severity drives colour, not status alone — a disabled service in an empty
 *  region should not scream. */

import { ExternalLink, LayoutGrid, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router'

import { useServicesMatrix } from '../../api/queries'
import type { ServiceCell, ServiceEntry, ServicesMatrixResponse } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { Badge } from '../../components/Badge'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { EnablementFlow } from './EnablementFlow'

function dotClass(cell: ServiceCell): string {
  if (cell.status === 'unknown') return 'border-2 border-lo bg-transparent' // hollow ring
  if (cell.status === 'enabled') return 'bg-ok'
  // disabled / partial: severity decides
  if (cell.severity === 'high') return 'bg-danger'
  if (cell.severity === 'medium') return 'bg-warn'
  return 'bg-lo'
}

const STATUS_LABEL: Record<ServiceCell['status'], string> = {
  enabled: 'Enabled',
  partial: 'Partial',
  disabled: 'Disabled',
  unknown: 'Unknown',
}

const SEVERITY_BADGE: Record<string, string> = {
  high: 'text-danger border-danger/40',
  medium: 'text-warn border-warn/40',
  low: 'text-lo border-line',
  none: 'text-ok border-ok/40',
  unknown: 'text-lo border-line',
}

export function ServicesPage() {
  const { alias } = useParams()
  const matrixQ = useServicesMatrix(alias)
  const [selected, setSelected] = useState<{ service: string; region: string } | null>(null)

  const body = matrixQ.data
  const selectedEntry = useMemo(() => {
    if (!body || !selected) return null
    const service = body.services.find((s) => s.key === selected.service)
    const cell = service?.cells[selected.region]
    return service && cell ? { service, cell } : null
  }, [body, selected])

  return (
    <div className="flex min-w-0 flex-1">
      <section className="flex min-w-0 flex-1 flex-col gap-4 px-5 pt-4 pb-3">
        <header className="flex flex-col gap-0.5">
          <p className="eyebrow font-mono">Account services · detection & assessment</p>
          <h1 className="font-display text-2xl font-medium text-hi">Services</h1>
        </header>

        {matrixQ.isPending && (
          <div className="flex flex-col gap-2">
            <Skeleton className="h-8 w-full bg-ink-2" />
            <Skeleton className="h-40 w-full bg-ink-2" />
          </div>
        )}
        {matrixQ.error && (
          <ErrorPanel message={matrixQ.error.message} onRetry={() => void matrixQ.refetch()} />
        )}

        {body && !body.enablement_role_deployed && (
          <p className="text-xs text-lo">
            Read-only: the enablement role is not deployed in this account — detection and
            assessment work, the Enable action stays off.
          </p>
        )}

        {body && body.regions.length === 0 && (
          <EmptyState
            icon={LayoutGrid}
            title="No regions"
            message="Run a collection first — the matrix is built from collected service status."
          />
        )}

        {body && body.regions.length > 0 && (
          <>
            <div className="overflow-x-auto rounded-lg border border-line">
              <table className="w-full text-sm">
                <thead className="bg-ink-1">
                  <tr className="text-left">
                    <th className="px-3 py-2 font-mono text-2xs tracking-wide text-lo uppercase">
                      Service
                    </th>
                    {body.regions.map((r) => (
                      <th
                        key={r}
                        className="px-3 py-2 text-center font-mono text-2xs tracking-wide text-lo uppercase"
                      >
                        {r}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {body.services.map((service) => (
                    <tr key={service.key} className="border-t border-line/60">
                      <td className="px-3 py-2.5 text-hi">
                        <span className="flex items-center gap-2">
                          {/* the matrix is service-level, so the filled square
                              IS the right family here (spec 3.2) */}
                          <AwsIcon
                            type={service.key}
                            family="service"
                            size="md"
                            className="rounded-[3px]"
                          />
                          <span>{service.display_name}</span>
                        </span>
                      </td>
                      {body.regions.map((region) => {
                        const cell = service.cells[region]
                        if (!cell) return <td key={region} />
                        const active =
                          selected?.service === service.key && selected.region === region
                        return (
                          <td key={region} className="px-3 py-1.5 text-center">
                            <button
                              title={cell.detail}
                              aria-label={`${service.display_name} in ${region}: ${cell.status}`}
                              onClick={() => setSelected({ service: service.key, region })}
                              className={`inline-flex items-center gap-2 rounded-md border px-2.5 py-1.5 transition-colors duration-150 ${
                                active
                                  ? 'border-accent bg-ink-2'
                                  : 'border-transparent hover:border-line hover:bg-ink-2'
                              }`}
                            >
                              <span
                                className={`inline-block size-2.5 rounded-full ${dotClass(cell)}`}
                              />
                              <span className="font-mono text-xs text-lo">
                                {STATUS_LABEL[cell.status]}
                              </span>
                            </button>
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-center gap-4 font-mono text-2xs text-lo">
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block size-2 rounded-full bg-ok" /> enabled
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block size-2 rounded-full bg-warn" /> partial / medium
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block size-2 rounded-full bg-danger" /> disabled · high
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block size-2 rounded-full bg-lo" /> disabled · low
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block size-2 rounded-full border-2 border-lo" /> unknown
              </span>
            </div>
          </>
        )}
      </section>

      {selectedEntry && body && alias && (
        <ServicePanel
          alias={alias}
          entry={selectedEntry.service}
          cell={selectedEntry.cell}
          body={body}
          onClose={() => setSelected(null)}
          onJump={(service, region) => setSelected({ service, region })}
        />
      )}
    </div>
  )
}

function ServicePanel({
  alias,
  entry,
  cell,
  body,
  onClose,
  onJump,
}: {
  alias: string
  entry: ServiceEntry
  cell: ServiceCell
  body: ServicesMatrixResponse
  onClose: () => void
  onJump: (service: string, region: string) => void
}) {
  const [enabling, setEnabling] = useState(false)

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  // a different cell selection always resets the flow
  useEffect(() => setEnabling(false), [entry.key, cell.region])

  const evidence = Object.entries(cell.evidence)

  return (
    <aside
      aria-label="Service detail"
      className="drawer-in relative flex w-[440px] shrink-0 flex-col overflow-y-auto border-l border-line bg-ink-1"
    >
      <button
        aria-label="Close detail"
        onClick={onClose}
        className="absolute top-4 right-4 z-10 rounded p-1 text-lo transition-colors duration-150 hover:text-hi"
      >
        <X size={16} />
      </button>

      <div className="flex flex-col gap-4 p-5">
        <header className="flex flex-col gap-1 pr-8">
          <p className="eyebrow font-mono">{cell.region}</p>
          <h2 className="font-display text-xl font-medium text-hi">{entry.display_name}</h2>
          <div className="flex items-center gap-2">
            <Badge mono>
              <span className="inline-flex items-center gap-1.5">
                <span className={`inline-block size-2 rounded-full ${dotClass(cell)}`} />
                {STATUS_LABEL[cell.status]}
              </span>
            </Badge>
            {cell.severity !== 'none' && (
              <span
                className={`rounded border px-1.5 py-0.5 font-mono text-2xs uppercase ${
                  SEVERITY_BADGE[cell.severity]
                }`}
              >
                {cell.severity}
              </span>
            )}
          </div>
        </header>

        <Section title="Status">
          <p className="text-sm text-hi">{cell.detail}</p>
          <p className="mt-1 text-xs text-lo">{cell.severity_reason}</p>
          {evidence.length > 0 && (
            <dl className="mt-2 flex flex-col gap-1 rounded-md border border-line bg-ink-2 p-2.5">
              {evidence.map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3">
                  <dt className="font-mono text-2xs text-lo">{k}</dt>
                  <dd className="truncate font-mono text-2xs text-hi" title={JSON.stringify(v)}>
                    {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </Section>

        <Section title="If enabled">
          <p className="text-sm text-hi">{entry.impact_if_enabled}</p>
        </Section>
        <Section title="Risk while off">
          <p className="text-sm text-hi">{entry.risk_if_not_enabled}</p>
        </Section>

        <Section title="Cost">
          {cell.cost_estimate ? (
            <>
              <p className="font-mono text-sm text-hi">
                ~${cell.cost_estimate.low_usd.toLocaleString()}–$
                {cell.cost_estimate.high_usd.toLocaleString()}/mo
              </p>
              <p className="mt-1 text-xs text-lo">{cell.cost_estimate.basis}</p>
            </>
          ) : (
            <p className="text-sm text-hi">{entry.cost_model}</p>
          )}
          <a
            href={entry.docs_url}
            target="_blank"
            rel="noreferrer"
            className="mt-1.5 inline-flex items-center gap-1 text-xs text-accent hover:underline"
          >
            pricing docs <ExternalLink size={11} />
          </a>
        </Section>

        {entry.depends_on.length > 0 && (
          <Section title="Depends on">
            <div className="flex flex-wrap gap-1.5">
              {entry.depends_on.map((dep) => {
                const depService = body.services.find((s) => s.key === dep)
                const depCell = depService?.cells[cell.region]
                return (
                  <button
                    key={dep}
                    onClick={() => onJump(dep, cell.region)}
                    className={`inline-flex items-center gap-1.5 rounded border px-2 py-1 font-mono text-xs transition-colors hover:border-accent ${
                      cell.dependencies_unmet.includes(dep)
                        ? 'border-warn/40 text-warn'
                        : 'border-line text-lo'
                    }`}
                  >
                    {depCell && (
                      <span className={`inline-block size-2 rounded-full ${dotClass(depCell)}`} />
                    )}
                    {depService?.display_name ?? dep}
                  </button>
                )
              })}
            </div>
          </Section>
        )}

        {cell.enable_available && enabling ? (
          <EnablementFlow
            alias={alias}
            region={cell.region}
            entry={entry}
            onClose={() => setEnabling(false)}
          />
        ) : (
          <div className="mt-1 flex flex-col gap-1.5 border-t border-line pt-4">
            <button
              disabled={!cell.enable_available}
              onClick={() => setEnabling(true)}
              className={
                cell.enable_available
                  ? 'h-9 rounded-md border border-accent bg-ink-2 text-sm text-accent transition-colors hover:bg-accent/10'
                  : 'h-9 cursor-not-allowed rounded-md border border-line bg-ink-2 text-sm text-lo opacity-60'
              }
            >
              Enable {entry.display_name}
            </button>
            {/* never a generic disabled button — always the reason */}
            {cell.enable_blocked_reason && (
              <p className="text-xs text-lo">{cell.enable_blocked_reason}</p>
            )}
          </div>
        )}
      </div>
    </aside>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-1">
      <h3 className="font-mono text-2xs tracking-wide text-lo uppercase">{title}</h3>
      {children}
    </section>
  )
}
