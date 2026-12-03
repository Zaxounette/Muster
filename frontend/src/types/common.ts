export type Result = 'conformant' | 'drifted' | 'unverifiable'
export type Phase = 'transient' | 'stuck' | null
export type Severity = 'critical' | 'high' | 'medium' | 'low'
export type FindingStatus = 'open' | 'acknowledged' | 'muted' | 'accepted' | 'closed'
export type HopStatus = 'ok' | 'drift' | 'warn' | 'unk'

export interface RunSummary {
  id: string
  scope?: string
  status: string
  started_at: string
  finished_at: string | null
  grants: number
}

export interface ChainStat {
  chain: string
  total: number
  conformant: number
  drifted: number
  unverifiable: number
  conformance_pct: number
}

export interface Tier {
  scope: string
  last_run: RunSummary | null
  watermark: string | null
}

export interface VendorIncident {
  app: string
  title: string
  impact: string
  state: string
  started_at: string | null
  updated_at?: string | null
  url: string
}

export interface VendorStatusRow {
  app: string
  state: string
  summary: string
  url: string
  checked_at: string | null
  error: string | null
}

export interface Overview {
  tenant: string
  tenant_name?: string
  product: Product
  sla_minutes: number
  /** Enabled connectors. Zero is a normal state (a fresh install). */
  connectors?: number
  grants: {
    total: number
    by_result: Record<Result, number>
    by_verification: Record<string, number>
  }
  findings: {
    open: number
    open_groups: number
    by_status: Record<string, number>
    by_severity: Record<Severity, number>
  }
  coverage_gaps: { grants: number; kinds: number }
  chains: ChainStat[]
  tiers: Tier[]
  vendor_status: VendorStatusRow[]
  active_incidents: VendorIncident[]
  last_run: RunSummary | null
  /** Triage first (design critique, board 1). */
  needs_action?: NeedsAction
  cadence?: { last_full_at: string | null; next_pass_at: string | null; scheduler_enabled: boolean }
  /** Baseline Watch only: the Leavers Watch line. Counts never mix. */
  leavers?: { open: number; stuck: number; people: number } | null
}

export interface StuckRootCause {
  id: string
  /** M3: the issue title, as in the list. */
  title?: string
  root: { kind: string; name: string }
  app: string
  group: string
  severity: Severity
  blast_radius: { affected: number; expected: number }
  oldest_age_minutes: number
  sla_minutes: number | null
  owner: string | null
  assignees: string[]
}

/** M2: breaks (access) and risks (configuration and accounts). */
export type IssueTab = 'breaks' | 'risks'

export interface NeedsAction {
  /** Breaks past the SLA: the navigation badge and this card, the same number. */
  stuck: number
  breaks_open?: number
  risks_open?: number
  transient: number
  people: number
  critical: number
  top: StuckRootCause[]
}


export type Product = 'baseline' | 'leavers'


export type ActionKind = 'acknowledge' | 'mute' | 'assign' | 'reopen'

export interface Capabilities {
  edition: string
  features: Record<string, boolean> & { multi_idp?: boolean }
}

