import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

import type { ResourceFilters } from '../../api/queries'

export type FilterKey = 'service' | 'type' | 'region' | 'state' | 'tag' | 'q'

/** All inventory state lives in the URL (brief 3.1) — this is the one writer. */
export function useInventoryParams() {
  const [params, setParams] = useSearchParams()

  const filters: ResourceFilters = {
    service: params.get('service') ?? undefined,
    type: params.get('type') ?? undefined,
    region: params.get('region') ?? undefined,
    state: params.get('state') ?? undefined,
    tag: params.get('tag') ?? undefined,
    q: params.get('q') ?? undefined,
    page: Math.max(1, Number(params.get('page')) || 1),
  }

  const nodeId = params.get('node')

  /** Set/clear filter keys; any filter change resets pagination. */
  const setFilters = useCallback(
    (patch: Partial<Record<FilterKey, string | null>>) => {
      setParams((p) => {
        for (const [key, value] of Object.entries(patch)) {
          if (value) p.set(key, value)
          else p.delete(key)
        }
        p.delete('page')
        return p
      })
    },
    [setParams],
  )

  const setPage = useCallback(
    (page: number) => {
      setParams((p) => {
        if (page > 1) p.set('page', String(page))
        else p.delete('page')
        return p
      })
    },
    [setParams],
  )

  const openNode = useCallback(
    (id: string | null) => {
      setParams((p) => {
        if (id) p.set('node', id)
        else p.delete('node')
        return p
      })
    },
    [setParams],
  )

  return { filters, nodeId, setFilters, setPage, openNode }
}
