/** Hand-written mirrors of the Pydantic models (brief section 2 — no codegen). */

export type RelationType =
  | 'CONTAINS'
  | 'IN_SUBNET'
  | 'MEMBER_OF'
  | 'SECURED_BY'
  | 'ALLOWS'
  | 'TARGETS'
  | 'ATTACHED_TO'
  | 'ROUTES_TO'
  | 'ASSOCIATED_WITH'
  | 'USES_ROLE'
  | 'LAUNCHED_FROM'
  | 'SNAPSHOT_OF'
  | 'PEERED_WITH'
  | 'ENDPOINT_FOR'

export interface Node {
  id: string
  account_id: string
  region: string
  service: string
  resource_type: string
  name: string
  arn: string | null
  state: string | null
  tags: Record<string, string>
  properties: Record<string, unknown>
  collected_at: string
  collection_id: string
}

export interface Edge {
  id: string
  source_id: string
  target_id: string
  relation: RelationType
  properties: Record<string, unknown>
  collected_at: string
  collection_id: string
}

export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface NodeSummary {
  id: string
  name: string
  service: string
  resource_type: string
  region: string
  state: string | null
}

export interface RelatedEdge {
  relation: RelationType
  properties: Record<string, unknown>
  /** null → dangling reference */
  peer: NodeSummary | null
  peer_id: string
}

export interface NodeDetail {
  node: Node
  outbound: RelatedEdge[]
  inbound: RelatedEdge[]
}

export type RunStatus = 'running' | 'success' | 'partial' | 'failed'

export interface CollectionRun {
  id: string
  account_alias: string
  started_at: string
  finished_at: string | null
  status: RunStatus
  stats: {
    nodes?: number
    edges?: number
    duration_s?: number
    per_service?: Record<string, unknown>
  }
  errors: unknown[]
}

export interface Account {
  alias: string
  account_id: string
  role_arn: string
  external_id_ref: string | null
  regions: string[]
  client_name: string | null
  profile: string | null
  enabled: boolean
  created_at: string | null
}

export interface AccountWithStatus {
  account: Account
  last_run: CollectionRun | null
}

export interface AccountCreate {
  alias: string
  account_id: string
  role_arn: string
  regions: string[]
  client_name?: string | null
  profile?: string | null
}

export interface Summary {
  last_run: CollectionRun | null
  by_service: Record<string, number>
  /** keys are `service:resource_type` */
  by_type: Record<string, number>
  by_region: Record<string, number>
}

export interface GraphPayload {
  collection_id: string
  nodes: Node[]
  edges: Edge[]
}

// --- reachability (spec Section 2) ------------------------------------------

export type Protocol = 'tcp' | 'udp' | 'icmp'
export type Verdict = 'reachable' | 'blocked' | 'unknown'
export type CheckStatus = 'pass' | 'fail' | 'unknown' | 'skipped'

export interface ReachabilityQuery {
  source_id: string
  destination_id: string
  protocol: Protocol
  port: number | null
}

export interface NodeRef {
  id: string
  name: string
  resource_type: string
}

export interface CheckResult {
  check: string
  status: CheckStatus
  detail: string
  evidence: Record<string, unknown>
}

export interface Fix {
  summary: string
  cli: string
  risk_note: string | null
}

export interface ReachabilityVerdict {
  verdict: Verdict
  source: NodeRef
  destination: NodeRef
  protocol: string
  port: number | null
  checks: CheckResult[]
  blockers: CheckResult[]
  unknowns: string[]
  fixes: Fix[]
  evaluated_at: string
  collection_id: string
}

// --- exposure (spec Section 3) ----------------------------------------------

export type ExposureSeverity = 'open_admin' | 'open_service' | 'open_other'

export interface OpenPort {
  protocol: string
  from_port: number | null
  to_port: number | null
  cidr: string
  sg_id: string
  rule_ref: string
}

export interface ExposedResource {
  node_id: string
  name: string
  resource_type: string
  subnet_id: string | null
  vpc_id: string | null
  public_ip: string | null
  open_ports: OpenPort[]
  sg_rule_ids: string[]
  path: string[]
  severity: ExposureSeverity
}

export interface ExposureReport {
  collection_id: string
  computed_at: string
  resources: ExposedResource[]
}

// --- AI layer (Phase 4) -----------------------------------------------------

export interface ChatUsage {
  input_tokens: number
  output_tokens: number
}

/** SSE events emitted by POST /chat. */
export type ChatEvent =
  | { event: 'session'; data: { session_id: string; title: string } }
  | { event: 'text_delta'; data: { text: string } }
  | { event: 'tool_started'; data: { tool: string; input_summary: string } }
  | { event: 'tool_finished'; data: { tool: string; result_summary: string } }
  | { event: 'done'; data: { reason: string; usage: ChatUsage | null } }

export type AdvisorLens = 'cost' | 'optimization' | 'cleansing'
export type Severity = 'high' | 'medium' | 'low'

export interface Recommendation {
  title: string
  category: string
  severity: Severity
  resource_ids: string[]
  rationale: string
  action_cli: string | null
  monthly_estimate_usd: number | null
  estimate: boolean
  lens: AdvisorLens
  first_seen: string
  collection_id: string
}

export interface RecommendationsResponse {
  account: string
  count: number
  recommendations: Recommendation[]
}

export interface AdviseResponse {
  collection_id: string
  counts: Record<AdvisorLens, number>
}

export interface PricingResult {
  service_code: string
  description: string
  unit: string
  price_usd: number
  monthly_usd: number | null
  region: string
  attributes: Record<string, string>
}

export interface PricingSearchResponse {
  query: string
  label: string
  region: string
  available: boolean
  results: PricingResult[]
}

// --- EC2 pricing explorer (filter-driven Pricing tab) ------------------------

export type PurchaseOption =
  | 'on_demand'
  | 'reserved_1y'
  | 'reserved_3y'
  | 'compute_sp_1y'
  | 'compute_sp_3y'
  | 'ec2_sp_1y'
  | 'ec2_sp_3y'
  | 'spot'

export interface Ec2PricingOptions {
  available: boolean
  reason: string | null
  families?: string[]
  types_by_family?: Record<string, string[]>
  operating_systems?: string[]
  regions?: string[]
  purchase_options?: PurchaseOption[]
}

export interface Ec2QuoteRequest {
  instance_types: string[]
  operating_systems: string[]
  regions: string[]
  purchase_options: PurchaseOption[]
}

export interface Ec2QuoteRow {
  instance_type: string
  os: string
  region: string
  option: PurchaseOption
  term: string | null
  offering_class: string | null
  payment_option: string | null
  upfront_usd: number | null
  hourly_usd: number | null
  effective_hourly_usd: number
  monthly_usd: number
  savings_pct: number | null
  vcpu: string | null
  memory: string | null
  detail: string | null
}

export interface Ec2QuoteResponse {
  rows: Ec2QuoteRow[]
  notes: string[]
}

// --- Phase 5: services matrix (guarded enablement, read side) ----------------

export type ServiceStatus = 'enabled' | 'disabled' | 'partial' | 'unknown'
export type ServiceSeverity = 'high' | 'medium' | 'low' | 'none' | 'unknown'

export interface ServiceCostEstimate {
  low_usd: number
  high_usd: number
  basis: string
}

export interface ServiceCell {
  service_key: string
  region: string
  status: ServiceStatus
  detail: string
  evidence: Record<string, unknown>
  probe_error: string | null
  severity: ServiceSeverity
  severity_reason: string
  enable_available: boolean
  enable_blocked_reason: string | null
  dependencies_unmet: string[]
  cost_estimate: ServiceCostEstimate | null
}

export interface ServiceFormField {
  key: string
  label: string
  kind: 'text' | 'select' | 'checkbox'
  help: string
  required: boolean
  default: string | boolean | null
  options: string[]
}

export interface ServiceEntry {
  key: string
  display_name: string
  impact_if_enabled: string
  risk_if_not_enabled: string
  cost_model: string
  docs_url: string
  depends_on: string[]
  fields: ServiceFormField[]
  cells: Record<string, ServiceCell>
}

export interface ServicesMatrixResponse {
  account: string
  collection_id: string
  generated_at: string
  enablement_role_deployed: boolean
  regions: string[]
  services: ServiceEntry[]
}

// --- Phase 5 write path: plan -> confirm -> apply ----------------------------

export interface PlannedCall {
  service: string
  action: string
  params: Record<string, unknown>
  description: string
  idempotent: boolean
}

export interface PermissionCheck {
  action: string
  result: 'allowed' | 'denied' | 'unknown'
  detail: string | null
}

export interface EnablementPlan {
  id: string
  account_alias: string
  region: string
  service_key: string
  calls: PlannedCall[]
  probe_at_plan_time: { status: ServiceStatus; detail: string }
  permission_check: PermissionCheck[]
  warnings: string[]
  cost_note: string
  expires_at: string
  created_at: string
  status: string
}

export interface PrerequisiteFailure {
  message: string
  fix_cli: string[]
  required_bucket_policy: Record<string, unknown> | null
}

export interface EnablementCallResult {
  action: string
  description: string
  status: 'ok' | 'failed' | 'skipped'
  error: string | null
}

// --- Phase 6: graph diff (spec Section 2) -------------------------------------

export type Significance = 'security' | 'structural' | 'state' | 'config' | 'cosmetic'

export interface PropertyChange {
  path: string
  before: unknown
  after: unknown
}

export interface NodeChange {
  node_id: string
  name: string
  resource_type: string
  region: string
  changes: PropertyChange[]
  significance: Significance
}

export interface EdgeChange {
  edge_id: string
  relation: RelationType
  source_id: string
  target_id: string
  source_name: string
  target_name: string
  change: 'added' | 'removed' | 'modified'
  properties_before: Record<string, unknown> | null
  properties_after: Record<string, unknown> | null
  significance: Significance
}

export interface ExposureChange {
  node_id: string
  name: string
  resource_type: string
  before: ExposedResource
  after: ExposedResource
}

export interface ExposureDelta {
  newly_exposed: ExposedResource[]
  no_longer_exposed: ExposedResource[]
  changed_exposure: ExposureChange[]
}

export interface DiffSummary {
  total_changes: number
  nodes_added: number
  nodes_removed: number
  nodes_changed: number
  edges_added: number
  edges_removed: number
  edges_modified: number
  by_significance: Record<string, number>
  by_type: Record<string, number>
}

export interface GraphDiff {
  account_alias: string
  run_a: CollectionRun
  run_b: CollectionRun
  added_nodes: Node[]
  removed_nodes: Node[]
  changed_nodes: NodeChange[]
  added_edges: EdgeChange[]
  removed_edges: EdgeChange[]
  modified_edges: EdgeChange[]
  exposure_delta: ExposureDelta
  summary: DiffSummary
  ignored_paths_applied: string[]
  warnings: string[]
}

export interface RunsResponse {
  runs: CollectionRun[]
}

// --- Phase 6: CloudTrail timeline (spec Section 4) ----------------------------

export interface TimelineEvent {
  event_id: string
  event_time: string
  event_name: string
  event_source: string
  region: string
  username: string
  user_arn: string
  source_ip: string
  error_code: string | null
  resources: { type: string; name: string }[]
  /** CANDIDATE matches against the latest graph — heuristic, not proof */
  matched_node_ids: string[]
  /** set when ATLAS itself made the change (enablement plan session) */
  atlas_plan_prefix: string | null
}

export interface RegionFailure {
  region: string
  error: string
}

export interface TimelineResult {
  account_alias: string
  since: string
  until: string
  events: TimelineEvent[]
  region_failures: RegionFailure[]
  correlated_collection_id: string | null
  clamped_to_history: boolean
}

// --- Phase 6: tag compliance (spec Section 5) ---------------------------------

export interface TagPolicy {
  required_keys: string[]
  allowed_values: Record<string, string[]>
  applies_to_types: string[]
}

export type TagPolicySource = 'account' | 'default' | null

export interface TagPolicyResponse {
  policy: TagPolicy | null
  source: TagPolicySource
}

export interface TagOffender {
  node_id: string
  name: string
  resource_type: string
  service: string
  region: string
  missing: string[]
  invalid: Record<string, string>
}

export interface KeyCoverage {
  key: string
  present: number
  coverage_pct: number
}

export interface DriftVariant {
  value: string
  count: number
  sample_names: string[]
}

export interface KeyDrift {
  key: string
  canonical: string
  variants: DriftVariant[]
}

export interface TagComplianceReport {
  account_alias: string
  collection_id: string
  policy: TagPolicy | null
  policy_source: TagPolicySource
  in_scope: number
  excluded: number
  compliant: number
  coverage_pct: number
  per_key: KeyCoverage[]
  per_service: Record<string, number>
  offenders: TagOffender[]
  drift: KeyDrift[]
}

export interface ApplyResult {
  plan_id: string
  status: 'applied' | 'failed'
  calls: EnablementCallResult[]
  remaining_cli: string[]
  probe_after: { status: ServiceStatus; detail: string } | null
  audit_id: string
}
