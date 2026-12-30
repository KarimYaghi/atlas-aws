import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { ApiError } from '../../api/client'
import { endpoints, useAccounts, useRun } from '../../api/queries'
import { useToast } from '../../components/Toast'

/** Collection trigger + polling (brief 3.4): POST collect → poll the run every
 * 2s → invalidate everything and toast. A 409 attaches to the run already
 * in flight instead of erroring. */
export function useCollection(alias: string | undefined) {
  const [runId, setRunId] = useState<string | null>(null)
  const queryClient = useQueryClient()
  const toast = useToast()
  const { data: accounts } = useAccounts()
  const runQ = useRun(runId)

  // a collection already running server-side (e.g. page reload mid-run) is adopted
  const lastRun = accounts?.find((a) => a.account.alias === alias)?.last_run
  useEffect(() => {
    if (lastRun?.status === 'running') setRunId((id) => id ?? lastRun.id)
  }, [lastRun])

  const start = useMutation({
    mutationFn: () => endpoints.startCollection(alias!),
    onSuccess: ({ run_id }) => setRunId(run_id),
    onError: async (err) => {
      if (err instanceof ApiError && err.status === 409) {
        // already running — find and poll that run instead
        const fresh = await queryClient.fetchQuery({
          queryKey: ['accounts'],
          queryFn: endpoints.listAccounts,
        })
        const running = fresh.find((a) => a.account.alias === alias)?.last_run
        if (running?.status === 'running') setRunId(running.id)
      } else {
        toast.push('danger', err instanceof ApiError ? err.message : 'Collection failed to start.')
      }
    },
  })

  const run = runQ.data
  useEffect(() => {
    if (!runId || !run || run.id !== runId || run.status === 'running') return
    setRunId(null)
    void queryClient.invalidateQueries()
    const nodes = run.stats.nodes ?? 0
    const edges = run.stats.edges ?? 0
    if (run.status === 'success') {
      toast.push('ok', `Collection finished — ${nodes} nodes, ${edges} edges`)
    } else if (run.status === 'partial') {
      toast.push(
        'warn',
        `Collection partial — ${nodes} nodes, ${edges} edges, ${run.errors.length} collector error${
          run.errors.length === 1 ? '' : 's'
        }`,
      )
    } else {
      toast.push('danger', 'Collection failed — check the API logs.')
    }
  }, [runId, run, queryClient, toast])

  return {
    collecting: start.isPending || !!runId,
    start: () => {
      if (alias && !start.isPending && !runId) start.mutate()
    },
  }
}
