import { Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useParams, useSearchParams } from 'react-router'

/** Global search — writes the `q` param the inventory table filters on. */
export function GlobalSearch() {
  const { alias } = useParams()
  const [params, setParams] = useSearchParams()
  const urlQ = params.get('q') ?? ''
  const [value, setValue] = useState(urlQ)
  const debounce = useRef<number>(undefined)

  // URL is the source of truth: adopt external changes (chip removal, deep link)
  useEffect(() => setValue(urlQ), [urlQ])

  useEffect(() => () => window.clearTimeout(debounce.current), [])

  function onChange(next: string) {
    setValue(next)
    window.clearTimeout(debounce.current)
    debounce.current = window.setTimeout(() => {
      setParams(
        (p) => {
          if (next) p.set('q', next)
          else p.delete('q')
          p.delete('page')
          return p
        },
        { replace: true },
      )
    }, 300)
  }

  return (
    <label className="relative ml-auto block w-64">
      <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-lo" />
      <input
        type="search"
        value={value}
        disabled={!alias}
        onChange={(e) => onChange(e.target.value)}
        placeholder="Search name or ARN…"
        aria-label="Search resources"
        className="h-8 w-full rounded-md border border-line bg-ink-2 pr-2.5 pl-8 text-sm text-hi transition-colors duration-150 placeholder:text-lo disabled:opacity-50"
      />
    </label>
  )
}
