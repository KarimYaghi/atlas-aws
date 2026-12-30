import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, toQuery } from './client'
import type {
  Account,
  AccountCreate,
  AccountWithStatus,
  AdviseResponse,
  ApplyResult,
  CollectionRun,
  Ec2PricingOptions,
  EnablementPlan,
  Ec2QuoteRequest,
  Ec2QuoteResponse,
  ExposureReport,
  GraphDiff,
  GraphPayload,
  Node,
  NodeDetail,
  Page,
  PricingSearchResponse,
  ReachabilityQuery,
  ReachabilityVerdict,
  RecommendationsResponse,
  RunsResponse,
  ServicesMatrixResponse,
  Summary,
  TagComplianceReport,
  TagPolicy,
  TagPolicyResponse,
  TimelineResult,
} from './types'

export const PAGE_SIZE = 50

export interface ResourceFilters {
  service?: string
  type?: string
  region?: string
  state?: string
  tag?: string
  q?: string
  page: number // 1-based
}

// --- endpoint fns -----------------------------------------------------------

export const endpoints = {
  listAccounts: () => api<AccountWithStatus[]>('/accounts'),
  createAccount: (payload: AccountCreate) =>
    api<Account>('/accounts', { method: 'POST', body: JSON.stringify(payload) }),
  summary: (alias: string) => api<Summary>(`/accounts/${encodeURIComponent(alias)}/summary`),
  listResources: (alias: string, f: ResourceFilters) =>
    api<Page<Node>>(
      `/accounts/${encodeURIComponent(alias)}/resources${toQuery({
        service: f.service,
        type: f.type,
        region: f.region,
        state: f.state,
        tag: f.tag,
        q: f.q,
        limit: PAGE_SIZE,
        offset: (f.page - 1) * PAGE_SIZE,
      })}`,
    ),
  getResource: (alias: string, nodeId: string) =>
    api<NodeDetail>(
      `/accounts/${encodeURIComponent(alias)}/resources/${encodeURIComponent(nodeId)}`,
    ),
  startCollection: (alias: string) =>
    api<{ run_id: string }>(`/accounts/${encodeURIComponent(alias)}/collect`, { method: 'POST' }),
  getRun: (runId: string) => api<CollectionRun>(`/runs/${encodeURIComponent(runId)}`),
  getGraph: (alias: string) => api<GraphPayload>(`/accounts/${encodeURIComponent(alias)}/graph`),
  getExposure: (alias: string) =>
    api<ExposureReport>(`/accounts/${encodeURIComponent(alias)}/exposure`),
  checkReachability: (alias: string, query: ReachabilityQuery) =>
    api<ReachabilityVerdict>(`/accounts/${encodeURIComponent(alias)}/reachability`, {
      method: 'POST',
      body: JSON.stringify(query),
    }),
  verifyReachability: (alias: string, query: ReachabilityQuery) =>
    api<ReachabilityVerdict>(`/accounts/${encodeURIComponent(alias)}/reachability/verify`, {
      method: 'POST',
      body: JSON.stringify(query),
    }),
  advise: (alias: string) =>
    api<AdviseResponse>(`/accounts/${encodeURIComponent(alias)}/advise`, { method: 'POST' }),
  getRecommendations: (alias: string) =>
    api<RecommendationsResponse>(`/accounts/${encodeURIComponent(alias)}/recommendations`),
  searchPricing: (q: string, region: string) =>
    api<PricingSearchResponse>(`/pricing/search${toQuery({ q, region })}`),
  servicesMatrix: (alias: string) =>
    api<ServicesMatrixResponse>(`/accounts/${encodeURIComponent(alias)}/services`),
  createEnablementPlan: (alias: string, key: string, region: string, fields: Record<string, unknown>) =>
    api<EnablementPlan>(
      `/accounts/${encodeURIComponent(alias)}/services/${encodeURIComponent(key)}/plan`,
      { method: 'POST', body: JSON.stringify({ region, fields }) },
    ),
  applyEnablementPlan: (planId: string, confirmation: string) =>
    api<ApplyResult>(`/plans/${encodeURIComponent(planId)}/apply`, {
      method: 'POST',
      body: JSON.stringify({ confirmation }),
    }),
  ec2PricingOptions: () => api<Ec2PricingOptions>('/pricing/ec2/options'),
  ec2Quote: (req: Ec2QuoteRequest) =>
    api<Ec2QuoteResponse>('/pricing/ec2/quote', { method: 'POST', body: JSON.stringify(req) }),
  // Phase 6
  listRuns: (alias: string) =>
    api<RunsResponse>(`/accounts/${encodeURIComponent(alias)}/runs`),
  getDiff: (alias: string, p: { a?: string; b?: string; since?: string; includeNoise?: boolean }) =>
    api<GraphDiff>(
      `/accounts/${encodeURIComponent(alias)}/diff${toQuery({
        a: p.a,
        b: p.b,
        since: p.since,
        include_noise: p.includeNoise ? 'true' : undefined,
      })}`,
    ),
  getTimeline: (alias: string, p: TimelineParams) =>
    api<TimelineResult>(
      `/accounts/${encodeURIComponent(alias)}/timeline${toQuery({
        since: p.since,
        until: p.until,
        resource_id: p.resourceId,
        event_name: p.eventName,
        username: p.username,
        limit: p.limit,
      })}`,
    ),
  getTagCompliance: (alias: string) =>
    api<TagComplianceReport>(`/accounts/${encodeURIComponent(alias)}/tag-compliance`),
  getTagPolicy: (alias: string) =>
    api<TagPolicyResponse>(`/accounts/${encodeURIComponent(alias)}/tag-policy`),
  putTagPolicy: (alias: string, policy: TagPolicy) =>
    api<TagPolicyResponse>(`/accounts/${encodeURIComponent(alias)}/tag-policy`, {
      method: 'PUT',
      body: JSON.stringify(policy),
    }),
  deleteTagPolicy: (alias: string) =>
    api<{ deleted: boolean }>(`/accounts/${encodeURIComponent(alias)}/tag-policy`, {
      method: 'DELETE',
    }),
}

export interface TimelineParams {
  since?: string
  until?: string
  resourceId?: string
  eventName?: string
  username?: string
  limit?: number
}

// --- hooks ------------------------------------------------------------------

export function useAccounts() {
  return useQuery({ queryKey: ['accounts'], queryFn: endpoints.listAccounts })
}

export function useCreateAccount() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: endpoints.createAccount,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['accounts'] }),
  })
}

export function useSummary(alias: string | undefined) {
  return useQuery({
    queryKey: ['summary', alias],
    queryFn: () => endpoints.summary(alias!),
    enabled: !!alias,
  })
}

export function useResources(
  alias: string | undefined,
  filters: ResourceFilters,
  opts: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: ['resources', alias, filters],
    queryFn: () => endpoints.listResources(alias!, filters),
    enabled: !!alias && (opts.enabled ?? true),
    placeholderData: keepPreviousData,
  })
}

export function useResource(alias: string | undefined, nodeId: string | null) {
  return useQuery({
    queryKey: ['resource', alias, nodeId],
    queryFn: () => endpoints.getResource(alias!, nodeId!),
    enabled: !!alias && !!nodeId,
  })
}

export function useGraph(alias: string | undefined, opts: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['graph', alias],
    queryFn: () => endpoints.getGraph(alias!),
    enabled: !!alias && (opts.enabled ?? true),
  })
}

export function useExposure(alias: string | undefined, opts: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['exposure', alias],
    queryFn: () => endpoints.getExposure(alias!),
    enabled: !!alias && (opts.enabled ?? true),
  })
}

export function useReachabilityCheck(alias: string | undefined) {
  return useMutation({
    mutationFn: (query: ReachabilityQuery) => endpoints.checkReachability(alias!, query),
  })
}

export function useReachabilityVerify(alias: string | undefined) {
  return useMutation({
    mutationFn: (query: ReachabilityQuery) => endpoints.verifyReachability(alias!, query),
  })
}

export function useRecommendations(alias: string | undefined, opts: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['recommendations', alias],
    queryFn: () => endpoints.getRecommendations(alias!),
    enabled: !!alias && (opts.enabled ?? true),
  })
}

export function useAdvise(alias: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => endpoints.advise(alias!),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['recommendations', alias] }),
  })
}

export function usePricingSearch() {
  return useMutation({
    mutationFn: ({ q, region }: { q: string; region: string }) =>
      endpoints.searchPricing(q, region),
  })
}

/** Phase 5 services matrix — status, severity and enablement availability. */
export function useServicesMatrix(alias: string | undefined) {
  return useQuery({
    queryKey: ['services', alias],
    queryFn: () => endpoints.servicesMatrix(alias!),
    enabled: !!alias,
  })
}

export function useCreateEnablementPlan(alias: string | undefined) {
  return useMutation({
    mutationFn: ({ key, region, fields }: {
      key: string
      region: string
      fields: Record<string, unknown>
    }) => endpoints.createEnablementPlan(alias!, key, region, fields),
  })
}

export function useApplyEnablementPlan(alias: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ planId, confirmation }: { planId: string; confirmation: string }) =>
      endpoints.applyEnablementPlan(planId, confirmation),
    // reflect the new service state in the matrix immediately
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['services', alias] }),
  })
}

/** Dropdown catalogs for the EC2 pricing explorer — cached 7 days server-side. */
export function useEc2PricingOptions() {
  return useQuery({
    queryKey: ['ec2-pricing-options'],
    queryFn: endpoints.ec2PricingOptions,
    staleTime: 60 * 60 * 1000,
  })
}

export function useEc2Quote() {
  return useMutation({ mutationFn: (req: Ec2QuoteRequest) => endpoints.ec2Quote(req) })
}

// --- Phase 6 hooks ------------------------------------------------------------

/** Finished runs, newest first — the diff run picker. */
export function useRuns(alias: string | undefined) {
  return useQuery({
    queryKey: ['runs', alias],
    queryFn: () => endpoints.listRuns(alias!),
    enabled: !!alias,
  })
}

export function useDiff(
  alias: string | undefined,
  params: { a?: string; b?: string; since?: string; includeNoise?: boolean },
  opts: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: ['diff', alias, params],
    queryFn: () => endpoints.getDiff(alias!, params),
    enabled: !!alias && (opts.enabled ?? true) && !!(params.a || params.since),
    placeholderData: keepPreviousData,
  })
}

/** CloudTrail timeline — cached-first server-side; the first uncached window
 *  can take a few seconds (LookupEvents is rate-limited to 2 req/s). */
export function useTimeline(
  alias: string | undefined,
  params: TimelineParams,
  opts: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: ['timeline', alias, params],
    queryFn: () => endpoints.getTimeline(alias!, params),
    enabled: !!alias && (opts.enabled ?? true),
    placeholderData: keepPreviousData,
    staleTime: 60 * 1000,
  })
}

export function useTagCompliance(alias: string | undefined, opts: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['tag-compliance', alias],
    queryFn: () => endpoints.getTagCompliance(alias!),
    enabled: !!alias && (opts.enabled ?? true),
  })
}

export function useTagPolicy(alias: string | undefined) {
  return useQuery({
    queryKey: ['tag-policy', alias],
    queryFn: () => endpoints.getTagPolicy(alias!),
    enabled: !!alias,
  })
}

export function useSaveTagPolicy(alias: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (policy: TagPolicy) => endpoints.putTagPolicy(alias!, policy),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['tag-policy', alias] })
      void queryClient.invalidateQueries({ queryKey: ['tag-compliance', alias] })
    },
  })
}

export function useDeleteTagPolicy(alias: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => endpoints.deleteTagPolicy(alias!),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['tag-policy', alias] })
      void queryClient.invalidateQueries({ queryKey: ['tag-compliance', alias] })
    },
  })
}

/** Poll a collection run every 2s until it leaves `running` (brief 3.4). */
export function useRun(runId: string | null) {
  return useQuery({
    queryKey: ['run', runId],
    queryFn: () => endpoints.getRun(runId!),
    enabled: !!runId,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 2000 : false),
    // keep polling while the tab is backgrounded — the finish toast and cache
    // invalidation must land even if the user tabs away during a collection
    refetchIntervalInBackground: true,
    // while polling we always want fresh state
    staleTime: 0,
  })
}
