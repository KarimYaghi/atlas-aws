import { useState } from 'react'

import type { ResourceFilters } from '../../api/queries'
import type { Node, Summary } from '../../api/types'
import { Badge } from '../../components/Badge'
import { Select } from '../../components/Select'
import type { FilterKey } from './useInventoryParams'

interface FilterBarProps {
  summary: Summary | undefined
  filters: ResourceFilters
  /** current page items — used to offer state options */
  items: Node[]
  onChange: (patch: Partial<Record<FilterKey, string | null>>) => void
}

export function FilterBar({ summary, filters, items, onChange }: FilterBarProps) {
  const [tagDraft, setTagDraft] = useState('')

  // type options come from the summary for the chosen service (brief 3.2);
  // with no service selected they carry their service prefix and set both
  const typeEntries = Object.keys(summary?.by_type ?? {})
    .map((key) => {
      const [service = '', type = ''] = key.split(':', 2)
      return { service, type }
    })
    .filter((e) => !filters.service || e.service === filters.service)
    .sort((a, b) => a.service.localeCompare(b.service) || a.type.localeCompare(b.type))

  const typeOptions = typeEntries.map((e) => ({
    value: `${e.service}:${e.type}`,
    label: filters.service ? e.type : `${e.service}: ${e.type}`,
  }))
  const typeValue = filters.type ? `${filters.service ?? ''}:${filters.type}` : ''

  const regionOptions = Object.keys(summary?.by_region ?? {})
    .sort()
    .map((r) => ({ value: r, label: r }))

  const stateSet = new Set(items.map((n) => n.state).filter((s): s is string => !!s))
  if (filters.state) stateSet.add(filters.state)
  const stateOptions = [...stateSet].sort().map((s) => ({ value: s, label: s }))

  function commitTag() {
    const draft = tagDraft.trim()
    if (!draft) return
    onChange({ tag: draft.includes(':') ? draft : `${draft}:` })
    setTagDraft('')
  }

  const chips: { key: FilterKey; label: string }[] = []
  if (filters.service) chips.push({ key: 'service', label: `service ${filters.service}` })
  if (filters.type) chips.push({ key: 'type', label: `type ${filters.type}` })
  if (filters.region) chips.push({ key: 'region', label: `region ${filters.region}` })
  if (filters.state) chips.push({ key: 'state', label: `state ${filters.state}` })
  if (filters.tag) chips.push({ key: 'tag', label: `tag ${filters.tag}` })
  if (filters.q) chips.push({ key: 'q', label: `search "${filters.q}"` })

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Select
          placeholder="Type"
          value={typeValue}
          options={typeOptions}
          onChange={(v) => {
            if (!v) {
              onChange({ type: null })
              return
            }
            const [service = '', type = ''] = v.split(':', 2)
            onChange({ type, service })
          }}
        />
        <Select
          placeholder="Region"
          mono
          value={filters.region ?? ''}
          options={regionOptions}
          onChange={(v) => onChange({ region: v || null })}
        />
        <Select
          placeholder="State"
          value={filters.state ?? ''}
          options={stateOptions}
          onChange={(v) => onChange({ state: v || null })}
        />
        <input
          value={tagDraft}
          onChange={(e) => setTagDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              commitTag()
            }
          }}
          onBlur={commitTag}
          placeholder="tag key:value"
          aria-label="Filter by tag (key:value)"
          className="h-8 w-36 rounded-md border border-line bg-ink-2 px-2.5 font-mono text-xs text-hi transition-colors duration-150 placeholder:text-lo hover:border-lo"
        />
      </div>

      {chips.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {chips.map((c) => (
            <Badge
              key={c.key}
              mono
              onRemove={() => onChange({ [c.key]: null })}
              removeLabel={`Clear ${c.key} filter`}
            >
              {c.label}
            </Badge>
          ))}
          <button
            onClick={() =>
              onChange({ service: null, type: null, region: null, state: null, tag: null, q: null })
            }
            className="rounded px-1.5 py-0.5 text-2xs text-lo transition-colors duration-150 hover:text-hi"
          >
            clear all
          </button>
        </div>
      )}
    </div>
  )
}
