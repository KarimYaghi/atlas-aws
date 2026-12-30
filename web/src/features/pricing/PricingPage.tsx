/** Pricing tab: filter-driven EC2 explorer. Multi-tick dropdowns for family,
 *  type, OS, region and purchase option; one row per priced combination
 *  (On-Demand, Reserved terms, Savings Plans, current Spot). */

import { CircleDollarSign, Loader2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router'

import { useEc2PricingOptions, useEc2Quote, useSummary } from '../../api/queries'
import type { PurchaseOption } from '../../api/types'
import { Button } from '../../components/Button'
import { EmptyState } from '../../components/EmptyState'
import { MultiSelect } from '../../components/MultiSelect'

const MAX_COMBOS = 120 // keep in sync with the API cap

const OPTION_LABELS: Record<PurchaseOption, string> = {
  on_demand: 'On-Demand',
  reserved_1y: 'Reserved 1yr',
  reserved_3y: 'Reserved 3yr',
  compute_sp_1y: 'Compute SP 1yr',
  compute_sp_3y: 'Compute SP 3yr',
  ec2_sp_1y: 'EC2 Inst SP 1yr',
  ec2_sp_3y: 'EC2 Inst SP 3yr',
  spot: 'Spot (current)',
}

function usd(v: number | null | undefined, digits = 4) {
  return v == null ? '—' : `$${v.toLocaleString(undefined, { maximumFractionDigits: digits })}`
}

export function PricingPage() {
  const { alias } = useParams()
  const summaryQ = useSummary(alias)
  const optionsQ = useEc2PricingOptions()
  const quote = useEc2Quote()

  const [families, setFamilies] = useState<string[]>([])
  const [types, setTypes] = useState<string[]>([])
  const [oss, setOss] = useState<string[]>(['Linux'])
  const [regions, setRegions] = useState<string[]>([])
  const [purchase, setPurchase] = useState<string[]>(['on_demand'])

  const opts = optionsQ.data

  // default region to the account's most-populated region, once options load
  useEffect(() => {
    if (regions.length > 0 || !opts?.regions?.length) return
    const byRegion = summaryQ.data?.by_region
    const top = byRegion
      ? Object.entries(byRegion).sort((a, b) => b[1] - a[1])[0]?.[0]
      : undefined
    if (top && opts.regions.includes(top)) setRegions([top])
  }, [summaryQ.data, opts, regions.length])

  // types offered by the currently-ticked families
  const typeOptions = useMemo(() => {
    const byFamily = opts?.types_by_family ?? {}
    return families.flatMap((f) => byFamily[f] ?? []).map((t) => ({ value: t, label: t }))
  }, [families, opts])

  // dropping a family drops its ticked sizes
  useEffect(() => {
    const allowed = new Set(typeOptions.map((o) => o.value))
    setTypes((prev) => prev.filter((t) => allowed.has(t)))
  }, [typeOptions])

  // no specific sizes ticked -> quote every size of the selected families
  const effectiveTypes = types.length > 0 ? types : typeOptions.map((o) => o.value)
  const combos = effectiveTypes.length * oss.length * regions.length
  const overCap = combos > MAX_COMBOS
  const ready = combos > 0 && purchase.length > 0 && !overCap

  function run() {
    if (!ready) return
    quote.mutate({
      instance_types: effectiveTypes,
      operating_systems: oss,
      regions,
      purchase_options: purchase as PurchaseOption[],
    })
  }

  const body = quote.data

  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4 px-5 pt-4 pb-3">
      <header className="flex flex-col gap-0.5">
        <p className="eyebrow font-mono">AWS Price List · Savings Plans · Spot</p>
        <h1 className="font-display text-2xl font-medium text-hi">Pricing</h1>
      </header>

      {opts && !opts.available && (
        <p className="text-xs text-warn">
          Pricing lookups are not configured on this server
          {opts.reason ? ` — ${opts.reason}` : ''}. Set ATLAS_PRICING_PROFILE to an AWS
          profile with the pricing policy attached.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <MultiSelect
          placeholder="Family"
          mono
          widthClass="w-36"
          options={(opts?.families ?? []).map((f) => ({ value: f, label: f }))}
          selected={families}
          onChange={setFamilies}
          disabled={!opts?.available}
        />
        <MultiSelect
          placeholder={families.length && types.length === 0 ? 'Type · all sizes' : 'Type'}
          mono
          widthClass="w-44"
          options={typeOptions}
          selected={types}
          onChange={setTypes}
          disabled={families.length === 0}
        />
        <MultiSelect
          placeholder="OS"
          widthClass="w-40"
          options={(opts?.operating_systems ?? []).map((o) => ({ value: o, label: o }))}
          selected={oss}
          onChange={setOss}
          disabled={!opts?.available}
        />
        <MultiSelect
          placeholder="Region"
          mono
          widthClass="w-44"
          options={(opts?.regions ?? []).map((r) => ({ value: r, label: r }))}
          selected={regions}
          onChange={setRegions}
          disabled={!opts?.available}
        />
        <MultiSelect
          placeholder="Purchase option"
          widthClass="w-48"
          options={(opts?.purchase_options ?? []).map((p) => ({
            value: p,
            label: OPTION_LABELS[p] ?? p,
          }))}
          selected={purchase}
          onChange={setPurchase}
          disabled={!opts?.available}
        />
        <Button variant="primary" onClick={run} disabled={!ready || quote.isPending}>
          {quote.isPending ? <Loader2 size={14} className="animate-spin" /> : 'Get prices'}
        </Button>
        {combos > 0 && (
          <span className={`font-mono text-2xs ${overCap ? 'text-danger' : 'text-lo'}`}>
            {combos} combo{combos === 1 ? '' : 's'}
            {overCap ? ` — max ${MAX_COMBOS}, narrow the selection` : ''}
          </span>
        )}
      </div>

      {optionsQ.isLoading && (
        <p className="flex items-center gap-2 text-xs text-lo">
          <Loader2 size={12} className="animate-spin" /> Loading catalogs…
        </p>
      )}
      {optionsQ.error && <p className="text-xs text-danger">{optionsQ.error.message}</p>}
      {quote.error && <p className="text-xs text-danger">{quote.error.message}</p>}
      {body?.notes.map((n) => (
        <p key={n} className="text-xs text-warn">
          {n}
        </p>
      ))}

      {!body ? (
        <EmptyState
          icon={CircleDollarSign}
          title="Quote EC2 prices"
          message="Pick a family (and optionally sizes), OS, region and purchase options, then get prices. Multiple picks per dropdown are allowed."
        />
      ) : body.rows.length === 0 ? (
        <EmptyState
          icon={CircleDollarSign}
          title="No prices found"
          message="Nothing matched that combination — try a different region or OS."
        />
      ) : (
        <div className="min-h-0 flex-1 overflow-auto rounded-lg border border-line">
          <table className="w-full text-sm">
            <thead className="sticky top-0 z-10 bg-ink-1">
              <tr className="text-left">
                {['Type', 'vCPU', 'Mem', 'OS', 'Region', 'Option', 'Class · Payment'].map(
                  (h) => (
                    <th
                      key={h}
                      className="px-3 py-2 font-mono text-2xs tracking-wide text-lo uppercase"
                    >
                      {h}
                    </th>
                  ),
                )}
                {['Upfront', 'Eff. hourly', 'Monthly (730h)', 'vs OD'].map((h) => (
                  <th
                    key={h}
                    className="px-3 py-2 text-right font-mono text-2xs tracking-wide text-lo uppercase"
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.rows.map((r, i) => (
                <tr key={i} className="border-t border-line/60">
                  <td className="px-3 py-1.5 font-mono text-xs text-hi">{r.instance_type}</td>
                  <td className="px-3 py-1.5 font-mono text-xs text-lo">{r.vcpu ?? '—'}</td>
                  <td className="px-3 py-1.5 font-mono text-xs text-lo">{r.memory ?? '—'}</td>
                  <td className="px-3 py-1.5 text-xs text-hi">{r.os}</td>
                  <td className="px-3 py-1.5 font-mono text-xs text-lo">{r.region}</td>
                  <td className="px-3 py-1.5 text-xs text-hi">
                    {OPTION_LABELS[r.option] ?? r.option}
                    {r.option === 'spot' && r.detail ? (
                      <span className="ml-1 font-mono text-2xs text-lo">{r.detail}</span>
                    ) : null}
                  </td>
                  <td className="px-3 py-1.5 text-xs text-lo">
                    {[r.offering_class, r.payment_option].filter(Boolean).join(' · ') || '—'}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs text-lo">
                    {usd(r.upfront_usd, 0)}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs text-hi">
                    {usd(r.effective_hourly_usd)}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs text-hi">
                    {usd(r.monthly_usd, 2)}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs">
                    {r.savings_pct == null ? (
                      <span className="text-lo">—</span>
                    ) : r.savings_pct >= 0 ? (
                      <span className="text-ok">−{r.savings_pct}%</span>
                    ) : (
                      <span className="text-danger">+{Math.abs(r.savings_pct)}%</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
