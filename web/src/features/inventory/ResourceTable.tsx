import { ChevronLeft, ChevronRight, SearchX } from 'lucide-react'

import type { ApiError } from '../../api/client'
import { PAGE_SIZE } from '../../api/queries'
import type { Node, Page } from '../../api/types'
import { AwsIcon } from '../../components/AwsIcon'
import { Badge } from '../../components/Badge'
import { Button } from '../../components/Button'
import { EmptyState } from '../../components/EmptyState'
import { ErrorPanel } from '../../components/ErrorPanel'
import { Skeleton } from '../../components/Skeleton'
import { StatusDot } from '../../components/StatusDot'
import { utcStamp } from '../../lib/format'

const TH = 'eyebrow px-3 py-2.5 text-left font-normal'
const TD = 'px-3 py-2'

interface ResourceTableProps {
  data: Page<Node> | undefined
  isPending: boolean
  isStale: boolean
  error: ApiError | Error | null
  onRetry: () => void
  page: number
  onPage: (page: number) => void
  activeNodeId: string | null
  onOpen: (id: string) => void
}

function TagCell({ tags }: { tags: Record<string, string> }) {
  const entries = Object.entries(tags)
  if (entries.length === 0) return <span className="text-xs text-lo">—</span>
  const shown = entries.slice(0, 2)
  const extra = entries.length - shown.length
  // min-w-0 + overflow-hidden keep long tags from spilling into the Collected
  // column; each chip truncates, the +N count never clips.
  return (
    <span className="flex min-w-0 items-center gap-1 overflow-hidden">
      {shown.map(([k, v]) => (
        <Badge key={k} mono title={`${k}:${v}`} className="min-w-0 max-w-[5.5rem]">
          {k}:{v}
        </Badge>
      ))}
      {extra > 0 && (
        <Badge mono className="shrink-0" title={entries.slice(2).map(([k, v]) => `${k}:${v}`).join(', ')}>
          +{extra}
        </Badge>
      )}
    </span>
  )
}

export function ResourceTable({
  data,
  isPending,
  isStale,
  error,
  onRetry,
  page,
  onPage,
  activeNodeId,
  onOpen,
}: ResourceTableProps) {
  if (error) {
    return <ErrorPanel message={error.message} onRetry={onRetry} />
  }

  const rows = data?.items ?? []
  const total = data?.total ?? 0
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const from = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1
  const to = Math.min(page * PAGE_SIZE, total)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div
        className={`min-h-0 flex-1 overflow-auto rounded-lg border border-line bg-ink-1 transition-opacity duration-150 ${
          isStale ? 'opacity-60' : ''
        }`}
      >
        <table className="w-full min-w-[800px] table-fixed border-collapse text-sm">
          <thead className="sticky top-0 z-10 bg-ink-1">
            <tr className="border-b border-line">
              <th className={TH}>Name</th>
              <th className={`${TH} w-28`}>Type</th>
              <th className={`${TH} w-26`}>Region</th>
              <th className={`${TH} w-26`}>State</th>
              <th className={`${TH} w-56`}>Tags</th>
              <th className={`${TH} w-30`}>Collected</th>
            </tr>
          </thead>
          <tbody>
            {isPending &&
              Array.from({ length: 8 }, (_, i) => (
                <tr key={i} className="border-b border-line/50">
                  {Array.from({ length: 6 }, (_, j) => (
                    <td key={j} className={TD}>
                      <Skeleton className="h-4 w-4/5 bg-ink-2" />
                    </td>
                  ))}
                </tr>
              ))}

            {!isPending && rows.length === 0 && (
              <tr>
                <td colSpan={6}>
                  <EmptyState
                    icon={SearchX}
                    title="No resources match"
                    message="Adjust filters or run a collection."
                  />
                </td>
              </tr>
            )}

            {rows.map((node, i) => {
              const selected = node.id === activeNodeId
              return (
                <tr
                  key={node.id}
                  tabIndex={0}
                  aria-selected={selected}
                  onClick={() => onOpen(node.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      onOpen(node.id)
                    }
                  }}
                  style={{ '--stagger-i': Math.min(i, 15) } as React.CSSProperties}
                  className={`row-stagger cursor-pointer border-b border-line/50 transition-colors duration-150 ease-out last:border-b-0 ${
                    selected ? 'bg-ink-2 shadow-[inset_2px_0_0] shadow-accent' : 'hover:bg-ink-2'
                  }`}
                >
                  <td className={`${TD} text-hi`} title={node.name || node.id}>
                    <span className="flex min-w-0 items-center gap-2">
                      {/* resource family in rows — line-art, not saturated squares (spec 3.2) */}
                      <AwsIcon
                        type={node.resource_type}
                        name={node.name}
                        family="resource"
                        size="sm"
                      />
                      <span className="truncate">
                        {node.name || <span className="font-mono text-xs text-lo">{node.id}</span>}
                      </span>
                    </span>
                  </td>
                  <td className={`${TD} truncate text-lo`}>{node.resource_type}</td>
                  <td className={`${TD} truncate font-mono text-xs text-lo`}>{node.region}</td>
                  <td className={`${TD} whitespace-nowrap`}>
                    <StatusDot state={node.state} />
                  </td>
                  <td className={`${TD} overflow-hidden`}>
                    <TagCell tags={node.tags} />
                  </td>
                  <td className={`${TD} font-mono text-xs whitespace-nowrap text-lo`}>
                    {utcStamp(node.collected_at)}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <footer className="flex h-10 shrink-0 items-center justify-between pt-2">
        <span className="font-mono text-xs text-lo">
          {from}–{to} of {total}
        </span>
        <span className="flex items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            aria-label="Previous page"
            disabled={page <= 1}
            onClick={() => onPage(page - 1)}
          >
            <ChevronLeft size={14} />
          </Button>
          <span className="font-mono text-xs text-lo">
            {page}/{lastPage}
          </span>
          <Button
            size="sm"
            variant="ghost"
            aria-label="Next page"
            disabled={page >= lastPage}
            onClick={() => onPage(page + 1)}
          >
            <ChevronRight size={14} />
          </Button>
        </span>
      </footer>
    </div>
  )
}
