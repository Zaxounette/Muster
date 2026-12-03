import type { FindingStatus, HopStatus, Phase, Result, Severity } from './common'
import type { ChangeRecord } from './settings'
import type { TriagePhase } from './tests'

export interface GrantSummary {
  id: string
  person: { id: string; name: string }
  app: string
  group: string
  chain: string
  result: Result
}

export interface Grant extends GrantSummary {
  triage?: TriagePhase
  tenant: string
  baseline_id: string
  /** Set when two grants share a group: the binding that tells them apart. */
  binding?: string | null
  phase: Phase
  overdue_minutes?: number | null
  region: string | null
  verification: string
  expected: string | null
  actual: string | null
  updated_at: string
}

export interface Hop {
  ordinal: number
  kind: string
  name: string
  status: HopStatus
  detail: string
  evidence: string | null
  note: string | null
  caused_by: string | null
  /** What would unlock this step, when the plan hides it (coverage gap). */
  gap?: string | null
  /** The exact response the downstream tool gave for this step. */
  raw?: string | null
}

export interface GrantPeriod {
  id: number
  result: Result
  phase: string | null
  region: string | null
  verification: string
  expected: string
  actual: string
  first_seen_at: string
  last_confirmed_at: string
  ended_at: string | null
  end_reason: 'changed' | 'withdrawn' | null
  first_run_id: string | null
  last_run_id: string | null
  runs: number
  duration_seconds: number
  duration: string
  ongoing: boolean
  changes: { field: string; from: string | null; to: string | null }[]
  /** Generated for the development tenant; never real evidence. */
  synthetic: boolean
  /** The result, or "outage" when a vendor incident caused the only failure. */
  outcome: Result | 'outage'
  outage_effect: 'outage' | 'partial' | null
  outage: {
    incident_id: string
    app: string
    title: string
    impact: string
    state: string
    url: string
    started_at: string | null
    resolved_at: string | null
  } | null
}

export interface GrantDetail extends Grant {
  /** M1: an access, or a risk (no history, SLA or changes). */
  kind?: 'access' | 'risk'
  hops: Hop[]
  last_run_id: string | null
  /** Newest first. */
  history: GrantPeriod[]
  history_total: number
  history_since: string | null
  person_email?: string | null
  /** Administrative changes that touched this grant, newest first. */
  changes?: ChangeRecord[]
  lifecycle?: 'active' | 'mover' | 'leaver' | 'unmanaged' | 'connector' | null
  /** One sentence: what is wrong, and which step is the root cause. */
  summary?: string
  sla_minutes?: number | null
  /** The open finding on this grant, for the drawer's actions. */
  finding?: GrantFinding | null
}

export interface GrantFinding {
  id: string
  group_id: string
  status: FindingStatus
  severity: Severity
  assignee: string | null
  note: string | null
  age_minutes: number | null
  /** The step the finding's root cause is, as in the root cause list. */
  root_kind?: string
}


export interface GrantFilters {
  app: string
  result: string
  q: string
  /** M8: one lifecycle (Access' filter). */
  lifecycle?: 'active' | 'mover' | 'leaver' | 'all'
}

export interface GrantsResponse {
  total: number
  limit: number
  offset: number
  summary?: {
    total: number
    failing: number
    pending: number
    passing: number
    not_provable: number
  }
  grants: Grant[]
}

export interface CoverageGapGroup {
  app: string
  hop: { kind: string; name: string }
  requirement: string
  detail: string
  groups: string[]
  grants: number
  people: { id: string; name: string }[]
  first_seen: string
}

export interface CoverageGapsResponse {
  total: number
  groups: CoverageGapGroup[]
}

export type CoverageLevel =
  | 'verified_at_app'
  | 'app_presence'
  | 'config_and_logs'
  | 'idp_signals_only'
  | 'unverifiable'

export type CoverageActor = 'connector' | 'configuration' | 'plan' | 'vendor' | 'product'

/** coverage: a higher plan unlocks a read. accuracy: something is missing in a tool. */
export type CoveragePath = 'coverage' | 'accuracy'

export interface CoverageReason {
  code: string
  path: CoveragePath
  label: string
  actor: CoverageActor
  explanation: string
  next_step: string
  requirement: string | null
  step?: string | null
}

export interface CoverageBacklogItem extends CoverageReason {
  grants: number
  apps: string[]
  people: number
  examples: { grant_id: string; person: string; app: string; group: string }[]
}

export interface CoverageReport {
  summary: {
    grants: number
    levels: Record<CoverageLevel, number>
    verified_share: number
    with_reasons: number
    backlog_items: number
    paths: Record<CoveragePath, { items: number; grants: number }>
  }
  by_app: { app: string; total: number; levels: Record<CoverageLevel, number> }[]
  backlog: CoverageBacklogItem[]
  grants: {
    id: string
    person: { id: string; name: string }
    app: string
    group: string
    verification: CoverageLevel
    reasons: CoverageReason[]
  }[]
  trend: ({ date: string; total: number } & Record<CoverageLevel, number>)[]
}

