import { Check, ChevronDown, Search } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

export interface MultiSelectOption {
  value: string
  label: string
}

interface MultiSelectProps {
  /** button label when nothing is selected, e.g. "Family" */
  placeholder: string
  options: MultiSelectOption[]
  selected: string[]
  onChange: (values: string[]) => void
  /** show the search box (default: only when > 8 options) */
  searchable?: boolean
  mono?: boolean
  disabled?: boolean
  widthClass?: string
}

/** Multi-tick dropdown: search, select-all-visible, clear. Closes on outside
 *  click or Escape. Selection order is preserved. */
export function MultiSelect({
  placeholder,
  options,
  selected,
  onChange,
  searchable,
  mono,
  disabled,
  widthClass = 'w-44',
}: MultiSelectProps) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    function onDown(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false)
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase()
    if (!needle) return options
    return options.filter(
      (o) =>
        o.label.toLowerCase().includes(needle) || o.value.toLowerCase().includes(needle),
    )
  }, [options, q])

  const selectedSet = useMemo(() => new Set(selected), [selected])

  function toggle(value: string) {
    onChange(
      selectedSet.has(value) ? selected.filter((v) => v !== value) : [...selected, value],
    )
  }

  function selectVisible() {
    const merged = [...selected]
    for (const o of visible) if (!selectedSet.has(o.value)) merged.push(o.value)
    onChange(merged)
  }

  const showSearch = searchable ?? options.length > 8
  const summary =
    selected.length === 0
      ? placeholder
      : selected.length === 1
        ? (options.find((o) => o.value === selected[0])?.label ?? selected[0])
        : `${placeholder} · ${selected.length}`

  return (
    <div ref={rootRef} className={`relative ${widthClass}`}>
      <button
        type="button"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="listbox"
        className={`flex h-9 w-full items-center justify-between gap-1 rounded-md border bg-ink-2 px-2.5 text-sm transition-colors duration-150 disabled:opacity-50 ${
          open ? 'border-accent' : 'border-line hover:border-lo'
        } ${selected.length ? 'text-hi' : 'text-lo'} ${mono ? 'font-mono text-xs' : ''}`}
      >
        <span className="truncate">{summary}</span>
        <ChevronDown size={13} className="shrink-0 text-lo" />
      </button>

      {open && (
        <div className="absolute z-30 mt-1 w-full min-w-44 rounded-md border border-line bg-ink-1 shadow-lg">
          {showSearch && (
            <div className="relative border-b border-line/60 p-1.5">
              <Search
                size={12}
                className="pointer-events-none absolute top-1/2 left-3.5 -translate-y-1/2 text-lo"
              />
              <input
                autoFocus
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Filter…"
                className="h-7 w-full rounded border border-line bg-ink-2 pr-2 pl-6 font-mono text-xs text-hi placeholder:text-lo focus:border-accent"
              />
            </div>
          )}
          <div className="flex items-center justify-between border-b border-line/60 px-2 py-1">
            <button
              type="button"
              onClick={selectVisible}
              className="text-2xs text-lo transition-colors hover:text-accent"
            >
              Select {q ? 'matching' : 'all'}
            </button>
            <button
              type="button"
              onClick={() => onChange([])}
              className="text-2xs text-lo transition-colors hover:text-accent"
            >
              Clear
            </button>
          </div>
          <ul role="listbox" aria-multiselectable className="max-h-64 overflow-auto py-1">
            {visible.length === 0 && (
              <li className="px-2.5 py-1.5 text-xs text-lo">No matches</li>
            )}
            {visible.map((o) => {
              const active = selectedSet.has(o.value)
              return (
                <li key={o.value} role="option" aria-selected={active}>
                  <button
                    type="button"
                    onClick={() => toggle(o.value)}
                    className={`flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-xs transition-colors duration-100 hover:bg-ink-2 ${
                      active ? 'text-hi' : 'text-lo'
                    } ${mono ? 'font-mono' : ''}`}
                  >
                    <span
                      className={`flex size-3.5 shrink-0 items-center justify-center rounded-sm border ${
                        active ? 'border-accent bg-accent/15 text-accent' : 'border-line'
                      }`}
                    >
                      {active && <Check size={10} strokeWidth={3} />}
                    </span>
                    <span className="truncate">{o.label}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      )}
    </div>
  )
}
