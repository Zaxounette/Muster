import type { Product, Result } from './common'

export interface PersonFilter {
  id: string | null
  name: string
  email: string
  notInIdp: boolean
}

export interface PersonAccount {
  app: string
  source: string
  external_id: string
  status: string
  last_seen: string
  source_idp?: string | null
}

export interface PersonEntry {
  key: string
  name: string
  email: string
  person_id: string | null
  idp_status: string | null
  accounts: PersonAccount[]
  grants: number
  findings: {
    open: number
    worst: string | null
    baseline: number
    leavers: number
    lifecycle_past_sla: number
    lifecycle_inside_sla: number
    risks: number
  }
  lifecycle: 'active' | 'mover' | 'leaver' | 'unmanaged' | null
  flags: string[]
  product: Product
  department?: string
  title?: string
  standing_privileges?: string[]
  search_attributes?: string
}

export interface PersonPrivilege {
  app: string
  app_label: string
  privilege: string
}

export interface PersonLinkedApp {
  app: string
  app_label: string
  external_id: string
  email: string
  status: string
  privilege: string | null
  group_count: number | null
  observed_at: string | null
}

export interface PersonProfile {
  attributes: Record<string, string>
  standing_privileges: PersonPrivilege[]
  linked_apps: PersonLinkedApp[]
  last_observed_at: string | null
}

export interface PersonTool {
  app: string
  source: string
  external_id: string
  status: string
  last_seen: string
  privilege?: string | null
  source_idp?: string | null
  attributes: { name: string; value: string }[]
  /** Groups or teams; null when the connector cannot read them. */
  groups: string[] | null
}

/** M8 (P5): one expected access on the person page. */
export interface PersonAccess {
  grant_id: string
  app: string
  group: string
  baseline_id?: string
  resource?: string
  resource_type?: string
  lifecycle: 'active' | 'mover' | 'leaver' | 'unmanaged'
  result: string
  phase: string | null
  overdue_minutes?: number | null
  arrived_at: string | null
  minutes: number | null
  /** "12 min", "2 h", "3 days": the time from the expectation to the arrival. */
  took: string | null
  arrived_before_history: boolean
  /** The open issue of this access, if any. */
  issue_id: string | null
  /** Authoritative Test Detail group ID (failing/pending group_id or passing access:all:<app>). */
  test_id?: string
}

export interface PersonRisk {
  finding_id: string
  issue_id: string | null
  test_id?: string
  type_id?: string | null
  app: string
  label: string
  group?: string
  resource?: string
  resource_type?: string
  step: string
  first_seen: string
}

export interface PersonDetail extends PersonEntry {
  tools: PersonTool[]
  lifecycle_since: string | null
  access: PersonAccess[]
  risks: PersonRisk[]
  baseline_groups?: Record<string, string>
  profile?: PersonProfile
}

export interface PeopleResponse {
  total: number
  counts: { not_in_idp: number; active_after_exit: number; blocked_in_app: number; with_findings: number }
  sources: { source: string; apps: string[]; accounts: number; read_at: string }[]
  people: PersonEntry[]
}

/** Two products over one engine: expected access arrives, or a leaver's access is gone. */

export type LeaverState = 'access_remains' | 'not_proven' | 'exit_verified' | 'nothing_to_check'

export interface LeaverItem {
  person: { id: string; name: string; email: string }
  status: string
  left_at: string
  left_at_source: 'directory' | 'observed'
  minutes_since_left: number
  state: LeaverState
  /** Other ways in after the exit (tokens, app passwords). Never part of the result. */
  residual: ResidualItem[]
  grants: {
    id: string
    app: string
    group: string
    baseline_id: string
    chain: string
    result: Result
    phase: string | null
    actual: string
    verification: string
  }[]
}

export interface ResidualItem {
  app: string
  grant_id: string
  name: string
  status: 'ok' | 'warn' | 'drift' | 'unk'
  detail: string
  note: string | null
  proof_limit: string | null
}

export interface MoverItem {
  person: { id: string; name: string; email: string }
  moved_at: string
  minutes_since_moved: number
  state: LeaverState
  from_baselines: string[]
  now_baselines: string[]
  grants: LeaverItem['grants']
}


export interface MoversResponse {
  watch_days: number
  counts: Partial<Record<LeaverState, number>>
  movers: MoverItem[]
}

export interface LeaversResponse {
  watch_days: number
  counts: Partial<Record<LeaverState, number>>
  leavers: LeaverItem[]
}

