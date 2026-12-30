import type { Summary } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { Skeleton } from '../../components/Skeleton'

interface ServiceRailProps {
  summary: Summary | undefined
  selected: string | undefined
  onSelect: (service: string | null) => void
}

function railItemClass(active: boolean): string {
  return `relative flex h-8 w-full items-center justify-between rounded px-2.5 text-sm transition-colors duration-150 ease-out ${
    active
      ? 'bg-ink-2 text-hi before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-accent'
      : 'text-lo hover:bg-ink-2 hover:text-hi'
  }`
}

export function ServiceRail({ summary, selected, onSelect }: ServiceRailProps) {
  const services = Object.entries(summary?.by_service ?? {}).sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]),
  )
  const total = services.reduce((sum, [, n]) => sum + n, 0)

  return (
    <nav
      aria-label="Services"
      className="flex w-40 shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-line p-2"
    >
      <p className="eyebrow px-2.5 pt-1 pb-2">Services</p>

      {summary === undefined ? (
        Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-8" />)
      ) : (
        <>
          <button className={railItemClass(!selected)} onClick={() => onSelect(null)}>
            All
            <span className="font-mono text-xs">{total}</span>
          </button>
          {services.map(([service, count]) => (
            <button
              key={service}
              className={railItemClass(selected === service)}
              onClick={() => onSelect(service)}
            >
              <span className="flex min-w-0 items-center gap-2">
                <AwsIcon type={service} family="resource" size="sm" />
                <span className="truncate">{service}</span>
              </span>
              <span className="font-mono text-xs">{count}</span>
            </button>
          ))}
        </>
      )}
    </nav>
  )
}
