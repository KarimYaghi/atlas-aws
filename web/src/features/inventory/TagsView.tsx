/** Tags view (Phase 6 spec Section 5) — secondary view inside the Inventory
 *  tab (the nav is full). Coverage bar per required key, value-drift section
 *  (prod vs Prod is why cost reports lie), and a filterable offender table.
 *  Untaggable AWS-managed things are excluded from the math, and the header
 *  says how many. */

import { Tags } from 'lucide-react'
import { useMemo, useState } from 'react'

import {
  useDeleteTagPolicy,
  useSaveTagPolicy,
  useTagCompliance,
  useTagPolicy,
} from '../../api/queries'
import type { TagPolicy } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { Badge } from '../../components/Badge'
import { Button } from '../../components/Button'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'

const inputClass =
  'w-full rounded border border-line bg-ink-0 px-2 py-1.5 font-mono text-xs text-hi placeholder:text-lo focus:border-accent focus:outline-none'

function barColor(pct: number): string {
  if (pct >= 90) return 'bg-ok'
  if (pct >= 60) return 'bg-warn'
  return 'bg-danger'
}

function CoverageBar({ label, pct, detail }: { label: string; pct: number; detail?: string }) {
  return (
    <div className="flex items-center gap-3">
      <span className="w-28 shrink-0 truncate font-mono text-xs text-hi">{label}</span>
      <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-ink-2">
        <div
          className={`h-full rounded-full ${barColor(pct)}`}
          style={{ width: `${Math.max(pct, 2)}%` }}
        />
      </div>
      <span className="w-14 shrink-0 text-right font-mono text-xs text-hi">{pct}%</span>
      {detail && <span className="w-24 shrink-0 font-mono text-2xs text-lo">{detail}</span>}
    </div>
  )
}

function PolicyEditor({
  alias,
  initial,
  source,
  onDone,
}: {
  alias: string
  initial: TagPolicy | null
  source: 'account' | 'default' | null
  onDone: () => void
}) {
  const save = useSaveTagPolicy(alias)
  const remove = useDeleteTagPolicy(alias)
  const [required, setRequired] = useState((initial?.required_keys ?? []).join(', '))
  const [allowed, setAllowed] = useState(
    Object.entries(initial?.allowed_values ?? {})
      .map(([k, v]) => `${k}=${v.join(',')}`)
      .join('\n'),
  )
  const [appliesTo, setAppliesTo] = useState((initial?.applies_to_types ?? []).join(', '))

  function submit() {
    const allowedValues: Record<string, string[]> = {}
    for (const line of allowed.split('\n')) {
      const [key, values] = line.split('=', 2)
      if (key?.trim() && values?.trim())
        allowedValues[key.trim()] = values.split(',').map((v) => v.trim()).filter(Boolean)
    }
    const policy: TagPolicy = {
      required_keys: required.split(',').map((k) => k.trim()).filter(Boolean),
      allowed_values: allowedValues,
      applies_to_types: appliesTo.split(',').map((t) => t.trim()).filter(Boolean),
    }
    save.mutate(policy, { onSuccess: onDone })
  }

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-line bg-ink-1 p-4">
      <label className="flex flex-col gap-1 text-xs text-lo">
        Required keys (comma-separated)
        <input
          value={required}
          onChange={(e) => setRequired(e.target.value)}
          placeholder="Project, Env, Tier"
          className={inputClass}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-lo">
        Allowed values — one <span className="font-mono">Key=v1,v2</span> per line (optional)
        <textarea
          value={allowed}
          onChange={(e) => setAllowed(e.target.value)}
          placeholder={'Env=prod,staging,dev'}
          rows={3}
          className={inputClass}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-lo">
        Applies to resource types (comma-separated)
        <input
          value={appliesTo}
          onChange={(e) => setAppliesTo(e.target.value)}
          placeholder="instance, volume, db-instance"
          className={inputClass}
        />
      </label>
      {save.error && <p className="text-xs text-danger">{save.error.message}</p>}
      <div className="flex items-center gap-2">
        <Button size="sm" onClick={submit} disabled={save.isPending || !required.trim()}>
          {save.isPending ? 'Saving…' : 'Save policy'}
        </Button>
        <Button size="sm" variant="outline" onClick={onDone}>
          Cancel
        </Button>
        {source === 'account' && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => remove.mutate(undefined, { onSuccess: onDone })}
            disabled={remove.isPending}
          >
            Revert to default policy
          </Button>
        )}
      </div>
    </div>
  )
}

export function TagsView({ alias, onOpenNode }: { alias: string; onOpenNode: (id: string) => void }) {
  const complianceQ = useTagCompliance(alias)
  const policyQ = useTagPolicy(alias)
  const [editing, setEditing] = useState(false)
  const [filter, setFilter] = useState('')

  const report = complianceQ.data
  const offenders = useMemo(() => {
    const all = report?.offenders ?? []
    if (!filter.trim()) return all
    const q = filter.toLowerCase()
    return all.filter(
      (o) =>
        o.name.toLowerCase().includes(q) ||
        o.resource_type.includes(q) ||
        o.missing.some((k) => k.toLowerCase().includes(q)) ||
        Object.keys(o.invalid).some((k) => k.toLowerCase().includes(q)),
    )
  }, [report, filter])

  if (complianceQ.isPending || policyQ.isPending)
    return (
      <div className="flex flex-col gap-2">
        <Skeleton className="h-16 w-full bg-ink-2" />
        <Skeleton className="h-32 w-full bg-ink-2" />
      </div>
    )
  if (complianceQ.error)
    return (
      <ErrorPanel message={complianceQ.error.message} onRetry={() => void complianceQ.refetch()} />
    )
  if (!report) return null

  if (editing || !report.policy)
    return (
      <div className="flex max-w-xl flex-col gap-3">
        {!report.policy && (
          <p className="text-sm text-lo">
            No tag policy is configured for this account. Define the required keys to judge
            coverage against — MSP billing dies without tags.
          </p>
        )}
        <PolicyEditor
          alias={alias}
          initial={policyQ.data?.policy ?? null}
          source={policyQ.data?.source ?? null}
          onDone={() => setEditing(false)}
        />
      </div>
    )

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs text-lo">
          policy: {report.policy.required_keys.join(', ')}{' '}
          <span className="text-lo/70">({report.policy_source})</span>
        </span>
        <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
          Edit policy
        </Button>
      </div>

      {report.in_scope === 0 ? (
        <EmptyState
          icon={Tags}
          title="Nothing in scope"
          message="No collected resources match the policy's applies-to types."
        />
      ) : (
        <>
          <div className="flex flex-col gap-2 rounded-lg border border-line p-4">
            <CoverageBar
              label="overall"
              pct={report.coverage_pct}
              detail={`${report.compliant}/${report.in_scope} ok`}
            />
            {report.per_key.map((k) => (
              <CoverageBar
                key={k.key}
                label={k.key}
                pct={k.coverage_pct}
                detail={`${k.present}/${report.in_scope} set`}
              />
            ))}
            <p className="mt-1 font-mono text-2xs text-lo">
              {report.in_scope} resources judged · {report.excluded} excluded as
              untaggable/AWS-managed
            </p>
          </div>

          {report.drift.length > 0 && (
            <div className="flex flex-col gap-2 rounded-lg border border-warn/40 p-4">
              <p className="font-mono text-2xs tracking-wide text-warn uppercase">
                Value drift — same key, different spellings
              </p>
              {report.drift.map((d) => (
                <div key={`${d.key}-${d.canonical}`} className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs text-hi">{d.key}</span>
                  {d.variants.map((v) => (
                    <Badge key={v.value} mono title={v.sample_names.join(', ')}>
                      {v.value} × {v.count}
                    </Badge>
                  ))}
                  <span className="text-2xs text-lo">
                    pick one spelling — cost allocation groups these separately
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <p className="eyebrow font-mono">Offenders · {report.offenders.length}</p>
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="filter…"
                className="h-6 w-40 rounded border border-line bg-ink-0 px-2 font-mono text-xs text-hi placeholder:text-lo focus:border-accent focus:outline-none"
              />
            </div>
            {offenders.length === 0 ? (
              <p className="text-sm text-lo">
                {report.offenders.length === 0
                  ? 'Every in-scope resource satisfies the policy.'
                  : 'No offenders match the filter.'}
              </p>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-line">
                <table className="w-full text-sm">
                  <thead className="bg-ink-1">
                    <tr className="text-left">
                      {['Resource', 'Type', 'Region', 'Missing', 'Off-policy values'].map((h) => (
                        <th
                          key={h}
                          className="px-3 py-2 font-mono text-2xs tracking-wide text-lo uppercase"
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {offenders.slice(0, 200).map((o) => (
                      <tr key={o.node_id} className="border-t border-line/60">
                        <td className="px-3 py-2">
                          <button
                            onClick={() => onOpenNode(o.node_id)}
                            title={o.node_id}
                            className="max-w-64 truncate rounded border border-line bg-ink-2 px-2 py-0.5 text-sm text-hi transition-colors duration-150 hover:border-accent"
                          >
                            {o.name || o.node_id}
                          </button>
                        </td>
                        <td className="px-3 py-2 font-mono text-xs text-lo">
                          <span className="flex items-center gap-1.5">
                            <AwsIcon type={o.resource_type} name={o.name} family="resource" size="sm" />
                            <span>{o.resource_type}</span>
                          </span>
                        </td>
                        <td className="px-3 py-2 font-mono text-xs text-lo">{o.region}</td>
                        <td className="px-3 py-2 font-mono text-xs text-danger">
                          {o.missing.join(', ') || '—'}
                        </td>
                        <td className="px-3 py-2 font-mono text-xs text-warn">
                          {Object.entries(o.invalid)
                            .map(([k, v]) => `${k}=${v}`)
                            .join(', ') || '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {offenders.length > 200 && (
                  <p className="border-t border-line/60 px-3 py-2 font-mono text-2xs text-lo">
                    showing 200 of {offenders.length} — narrow the filter
                  </p>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
