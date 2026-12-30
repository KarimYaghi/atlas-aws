import { RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'

import { useAccounts } from '../../api/queries'
import { timeAgo } from '../../lib/format'
import { useCollection } from './useCollection'

/** Sidebar-bottom collection freshness + trigger (brief 3.1, 3.4). */
export function FreshnessWidget({ alias }: { alias?: string }) {
  const { data: accounts } = useAccounts()
  const { collecting, start } = useCollection(alias)

  // freshness ticks along without refetching
  const [, setTick] = useState(0)
  useEffect(() => {
    const t = window.setInterval(() => setTick((n) => n + 1), 60_000)
    return () => window.clearInterval(t)
  }, [])

  if (!alias) return null
  const lastRun = accounts?.find((a) => a.account.alias === alias)?.last_run

  let label: string
  let tone = 'text-lo'
  if (collecting) {
    label = 'collecting…'
  } else if (lastRun?.status === 'failed') {
    label = 'last collection failed'
    tone = 'text-danger'
  } else if (lastRun?.finished_at) {
    label = `collected ${timeAgo(lastRun.finished_at)}`
  } else {
    label = 'not collected yet'
  }

  return (
    <div className="flex items-center gap-1 px-1 max-[1100px]:justify-center max-[1100px]:px-0">
      <span className={`flex-1 truncate text-xs ${tone} max-[1100px]:hidden`} title={label}>
        {label}
      </span>
      <button
        aria-label={collecting ? 'Collection running' : 'Run collection'}
        title={collecting ? 'Collection running' : 'Run collection'}
        disabled={collecting}
        onClick={start}
        className="rounded p-1.5 text-lo transition-colors duration-150 ease-out hover:bg-ink-2 hover:text-hi disabled:cursor-default disabled:hover:bg-transparent"
      >
        <RefreshCw size={14} className={collecting ? 'animate-spin text-accent' : ''} />
      </button>
    </div>
  )
}
