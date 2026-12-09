import type { FindingStatus, HopStatus, IssueTab, Product, VendorIncident } from './common'
import type { GrantSummary } from './access'
import type { ChangeRecord } from './settings'

export interface UnifiedTestRow {
  id: string
  test_number?: number
  display_id?: string
  type_id: string
  title: string
  category: 'access' | 'risk'
  lifecycle: 'active' | 'mover' | 'leaver' | 'config' | 'all'
  lifecycles?: string[]
  app: string
  app_label: string
  status: 'failing' | 'pending' | 'passing' | 'deactivated' | 'not_provable'
  phase: 'stuck' | 'transient' | 'no_sla'
  affected_count: number
  evaluated_count: number
  evaluated_unit?: 'users' | 'resources'
  oldest_age_minutes: number | null
  overdue_minutes?: number
  sla_minutes: number | null
  grace_policy_key?: string | null
  grace_minutes?: number | null
  can_toggle: boolean
  enabled: boolean
  detail_route: string
  owners: string[]
  summary: string
  last_synced_at?: string | null
}

export interface UnifiedTestsResponse {
  items: UnifiedTestRow[]
  summary: {
    total: number
    failing: number
    pending?: number
    stuck: number
    transient: number
    passing: number
    deactivated: number
    not_provable: number
  }
}

export interface Finding {
  phase?: TriagePhase
  id: string
  /** M1: the finding is about an access (grant_id) or a risk (risk_id). */
  grant_id: string | null
  risk_id?: string | null
  grant: GrantSummary | null
  hop: { kind: string; name: string }
  root_kind: string
  group_id: string
  kind: string
  status: FindingStatus | 'passing' | 'deactivated'
  assignee: string | null
  note: string | null
  age_minutes: number | null
  first_seen: string
  last_seen: string
  muted_until: string | null
  vendor_incident: VendorIncident | null
}

/** Filter counts, before the app filter. */
export interface FilterCounts {
  app: Record<string, number>
}

export interface FindingsResponse {
  total: number
  findings: Finding[]
  counts?: FilterCounts
}

export interface FindingFilters {
  issues?: IssueTab
  /** M8: active or mover breaks (Issues' lifecycle filter); risks have none. */
  lifecycle?: 'active' | 'mover' | 'all'
  status: string
  kind: string
  app: string
  product?: Product
  /** IdP person id: only this person's findings. */
  person?: string
  /** Only findings assigned to me (my email, my name, the teams I follow). */
  mine?: boolean
}

/** A person from the people directory, to filter the findings by. */

export interface FindingGroupMember {
  finding_id: string
  /** M1: an access (grant_id) or a risk (risk_id); the other is null. */
  grant_id: string | null
  risk_id?: string | null
  person: { id: string; name: string; email?: string | null }
  lifecycle?: string
  baseline_id?: string | null
  group?: string | null
  resource?: string | null
  resource_url?: string | null
  resource_type?: string | null
  /** A finding type's row: what is specific to this affected item (v0.55.0). */
  detail?: string | null
  hop: { kind: string; name: string }
  kind: string
  status: FindingStatus | 'pending' | 'passing' | 'deactivated'
  age_minutes: number
  sla_minutes?: number | null
  overdue_minutes?: number
  pending?: boolean
  assignee: string | null
  note: string | null
  muted_until: string | null
  sla_met?: boolean | null
}

export type TriagePhase = 'stuck' | 'transient' | 'no_sla'

export interface PassingMember {
  grant_id: string
  person: { id: string; name: string; email?: string | null }
  lifecycle?: string
  baseline_id: string
  group: string
  resource?: string
  resource_url?: string | null
  resource_type?: string | null
  app: string
  verification: string
  result: string
}

export interface TestSlaPolicy {
  zero_sla: boolean
  scenario?: 'active' | 'leaver' | 'risk'
  grace_policy_key?: string | null
  effective_minutes?: number | null
  floor_minutes: number | null
  active_minutes: number | null
  mover_minutes: number | null
  leaver_minutes: number | null
}

export interface TestLogic {
  kind: 'access' | 'risk'
  summary: string
  sla_policy?: TestSlaPolicy
  baselines?: Array<{
    id: string
    when: string
    grants: Array<{ app: string; group?: string; role?: string; binding?: string; scope?: string }>
  }>
  check?: {
    type_id: string
    title: string
    source?: string
    defined_in?: string
    reported_by?: string[]
    step?: string | null
    updated?: string
    description?: string
    fix?: string[] | string
  }
}

export interface TestRunObservation {
  resource?: string
  resource_url?: string | null
  resource_type?: string | null
  baseline_id?: string
  step_name?: string
  detail?: string | null
  evidence?: string | null
  note?: string | null
  raw?: string | null
}

export interface TestEvidenceRun {
  run_id: string
  ran_at: string
  observed_at?: string | null
  scope: string
  status: 'failing' | 'pending' | 'passing' | 'not_provable' | 'deactivated'
  evaluated_count: number
  failing_count: number
  pending_count: number
  summary: string
  observations: TestRunObservation[]
  audit_events: ChangeRecord[]
}

export interface SlaHistory {
  days: Array<{ date: string; status: 'met' | 'missed' | 'unmonitored' }>
  summary: {
    monitored_days: number
    met_days: number
    missed_days: number
    unmonitored_days: number
  }
}

export interface FindingGroup {
  test_number?: number
  display_id?: string
  /** M4, the issue page: at most 3 sentences (what is wrong, who, since when). */
  what_happened?: string[]
  /** M4: one fix list, 5 steps at most. */
  fix?: string[]
  /** M3: "<what> · <where>", the same in every place (from the server). */
  title?: string
  /** M3: one line under the title in lists. */
  line?: string
  /** M2: a break (access) or a risk. */
  issue?: 'break' | 'risk'
  type_id?: string | null
  /** S3 (v0.61.0): tickets and messages where the team handles this root cause. */
  links?: RemediationLinkView[]
  /** The finding type's own words and catalog metadata. */
  finding_type?: {
    id: string
    kind?: 'type' | 'access_kind'
    title: string
    description: string
    fix: string[]
    step?: string | null
    updated?: string
    defined_in?: string
    used_by?: string[]
  } | null
  id: string
  /** Worst phase among the people it affects. */
  phase: TriagePhase
  /** The SLA window that applies (joiner, leaver or mover); null with no SLA. */
  sla_minutes: number | null
  overdue_minutes?: number
  lifecycle?: string | null
  lifecycles?: string[]
  root: {
    kind: string
    name: string
    status: HopStatus | null
    detail: string | null
    evidence: string | null
    note: string | null
    upstream: boolean
  }
  impacted: { kind: string; name: string }[]
  app: string
  group: string
  baseline_id: string
  chain: string
  kind: string
  status: FindingStatus | 'passing' | 'deactivated'
  by_status: Record<string, number>
  assignees: string[]
  blast_radius: { affected: number; expected: number }
  oldest_age_minutes: number
  first_seen: string
  last_seen: string
  vendor_incident: VendorIncident | null
  likely_cause?: ChangeRecord | null
  members: FindingGroupMember[]
  /** Root cause page only (GET /finding-groups/{id}). */
  summary?: string
  remedy?: { steps: string[]; console_url: string | null; console_label: string | null; plugin: string } | null
  related?: { id: string; root: { kind: string; name: string }; phase: TriagePhase; people: string[] }[]
  passing_members?: PassingMember[]
  passing_count?: number
  logic?: TestLogic
  evidence_runs?: TestEvidenceRun[]
  last_synced_at?: string | null
  sla_history?: SlaHistory
  can_toggle?: boolean
  enabled?: boolean
}

export interface FindingGroupsResponse {
  total: number
  findings: number
  groups: FindingGroup[]
  counts?: FilterCounts
  /** M2: the issues in each tab (after the status filter). */
  issues?: { breaks: number; risks: number }
  /** M8: open breaks for each lifecycle (active, mover, leaver). */
  lifecycles?: Record<string, number>
}

/** One finding type or access kind from the catalogs (v0.57.0, v0.59.0). */
export interface FindingTypeView {
  id: string
  kind: 'type' | 'access_kind'
  title: string
  description: string
  fix: string[]
  step: string | null
  /** The date its words last changed (YYYY-MM-DD). */
  updated: string
  defined_in: string
  used_by: string[]
  /** M9: rules, people, apps or limits. */
  group?: string | null
  /** M9: false when the tenant turned the check off. */
  enabled?: boolean
}

/** M9: a group of checks on Settings > Checks. */
export interface CheckGroup {
  id: string
  title: string
}

/** A finding type's own page: everything not about one finding (v0.59.0). */
export interface FindingTypeDetail extends FindingTypeView {
  now: {
    open_findings: number
    root_cause_count: number
    first_seen: string | null
    last_seen: string | null
    root_causes: { id: string; group: string; app: string; affected: number; product: 'baseline' | 'leavers' }[]
  }
  history: { at: string; actor: string; action: string; from: string | null; to: string | null; reason: string | null }[]
}

/** A ticket or message for a root cause (S3, v0.61.0). */
export interface RemediationLinkView {
  id: string
  url: string
  label: string
  added_by: string
  added_at: string
}

export interface GracePeriodTestRef {
  id: string
  test_number: number
  display_id: string
  title: string
  app: string
  app_label: string
  lifecycle: string
  status: string
  affected_count: number
  evaluated_count: number
  detail_route: string
}

export interface GracePeriodCoreEntry {
  key: 'active' | 'leaver' | string
  label: string
  minutes: number
  floor_minutes: number | null
  tests: GracePeriodTestRef[]
}

export interface GracePeriodConnectorEntry {
  key: string
  label: string
  configured_minutes: number | null
  effective_minutes: number
  inherits_default: boolean
  floor_minutes: number | null
  tests: GracePeriodTestRef[]
}

export interface GracePeriodsResponse {
  sla_minutes: number
  leaver_sla_minutes: number
  connector_grace_minutes: Record<string, number>
  core: GracePeriodCoreEntry[]
  connectors: GracePeriodConnectorEntry[]
}
