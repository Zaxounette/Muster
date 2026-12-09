export interface BaselineOptions {
  person: { id: string; name: string }
  access: { app: string; group: string; chain: string; from_baseline: string }
  options: { baseline_id: string; when: string; has_access: boolean }[]
}

export interface DisclosedPerson {
  id: string
  name: string
  email: string
}

export interface AddToBaselinePreview {
  baseline_id: string
  when: string
  access: string
  target: Record<string, unknown>
  chain: string
  mover: { id: string; name: string }
  already_in_baseline: boolean
  matched: DisclosedPerson[]
  people_gaining: DisclosedPerson[]
  already_have: DisclosedPerson[]
  change_yaml: string
  spec_version: { current: number | null; next: number | null }
  other_changes: number
  /** People who gain the access but are not in the IdP group; null if unread. */
  not_in_idp_group: DisclosedPerson[] | null
  idp_group: string
  risks: SpecRisk[]
}


export type ConnectorStatus =
  | 'healthy'
  | 'degraded'
  | 'error'
  | 'misconfigured'
  | 'unknown'
  | 'disabled'

export type CheckState = 'ok' | 'unavailable' | 'error' | 'skipped'

export interface ConnectorCapability {
  key: string
  label: string
  proves: string
  requirement: string
  optional: boolean
  state: CheckState | 'untested' | 'not_enabled'
  detail: string
}

export interface ConnectorCheck {
  name: string
  state: CheckState
  detail: string
  capability: string | null
}

export interface ConnectorTest {
  at: string | null
  status: 'ok' | 'degraded' | 'error' | 'unknown'
  by: string | null
  checks: ConnectorCheck[]
  granted_scopes: string[] | null
  missing_scopes: string[]
  rate_limit: string | null
  credential_expires_at: string | null
}

export interface ConnectorTier {
  scope: string
  interval_seconds: number
  last_run_at: string | null
  next_run_at: string | null
}

/** M14: which vendor object serves each tool (GET /connectors/{id}/mapping). */
export interface ConnectorMapping {
  setting: string
  title: string
  help: string
  tools: { app: string; label: string; current: string | null; proposed: string | null }[]
  options: { id: string; label: string; hint: string }[]
  error: string | null
}

export interface ConnectorBootstrap {
  title: string
  summary: string
  estimated_time: string
  action_url?: string | null
  action_label?: string | null
  snippet?: string | null
  snippet_language?: string | null
  steps: string[]
  notes?: string[]
}

export interface ConnectorVerificationTest {
  id?: string
  title: string
  kind: 'Access' | 'Risk' | string
  lifecycle?: 'active' | 'leaver' | string
}

export interface Connector {
  id: string
  label: string
  description: string
  /** M14: set when the connector maps a vendor object to each tool. */
  mapping?: { setting: string; title: string } | null
  enabled: boolean
  provides_directory?: boolean
  source: 'builtin' | 'entry_point'
  provides: string[]
  requires: string[]
  apps: string[]
  /** Verification tests powered or unlocked by this connector (optional from API). */
  tests?: ConnectorVerificationTest[]
  /** name is the variable (MUSTER_...); label is the plugin's human label. */
  settings: { name: string; label?: string; required: boolean; configured: boolean }[]
  status: ConnectorStatus
  status_reason: string
  health: {
    last_success_at: string | null
    last_error_at: string | null
    last_error: string | null
    last_pass_at: string | null
    last_pass_ok: number
    last_pass_errors: number
  } | null
  schedule: {
    scheduler_enabled: boolean
    tiers: ConnectorTier[]
    last_pass_at: string | null
    next_poll_at: string | null
  } | null
  capabilities: ConnectorCapability[]
  last_test: ConnectorTest | null
  status_pages: { app: string; state: string; checked_at: string | null }[]
  config: {
    source: 'database' | 'environment'
    updated_at: string | null
    updated_by: string | null
    fields: ConnectorConfigField[]
  }
}

export interface ConnectorConfigField {
  name: string
  env: string
  /** The plugin's human label (design critique, Later 15). */
  label?: string
  required: boolean
  secret: boolean
  origin: 'database' | 'environment' | 'unset'
  configured: boolean
  /** Plain settings only. A secret value never reaches the browser. */
  value?: string
  secret_state?: {
    kind: 'encrypted' | 'ref'
    ref: string | null
    set_at: string | null
    set_by: string | null
  } | null
}

export interface ConnectorSaveRequest {
  enabled: boolean
  values: Record<string, string>
  secrets: Record<string, { value?: string; ref?: string; clear?: boolean }>
  dry_run?: boolean
  force?: boolean
}

export interface ConnectorSaveResult {
  saved: boolean
  changes: string[]
  test: (ConnectorTest & { status: string }) | null
  /** The set of connectors is not complete yet; the save still happened. */
  warnings?: string[]
  connector?: Connector
}

export interface ConnectorsResponse {
  mode: string
  enabled: number
  available: number
  summary: Record<string, number>
  can_test: boolean
  can_write: boolean
  secret_key_configured: boolean
  file_refs_enabled: boolean
  connectors: Connector[]
}

export interface ChangeRecord {
  id: string
  source: string
  occurred_at: string
  actor: string
  action: string
  summary: string
  outcome: string | null
  groups: string[]
  people: string[]
  raw: string
  synthetic: boolean
  likely_cause: boolean
}
export interface SpecAccessRow {
  person: { id: string; name: string; email: string }
  app: string
  path: string
  group: string
  chain: string
  baselines: string[]
  from_baselines?: string[]
}

export interface SpecRisk {
  level: 'high' | 'medium' | 'low'
  code: string
  message: string
  baseline_id: string | null
}

export interface SpecDiff {
  tenant: { from: string; to: string }
  sla_minutes: { from: number; to: number }
  summary: {
    people: number
    grants: { from: number; to: number }
    gains: number
    losses: number
    moved: number
    people_gaining: number
    people_losing: number
    baselines_changed: number
    risks: Record<'high' | 'medium' | 'low', number>
    changed: boolean
  }
  baselines: {
    id: string
    change: 'added' | 'removed' | 'modified' | 'unchanged'
    when: { from: string | null; to: string | null }
    targets_added: string[]
    targets_removed: string[]
    matched: { from: number | null; to: number | null }
  }[]
  gains: SpecAccessRow[]
  losses: SpecAccessRow[]
  moved: SpecAccessRow[]
  chains: { chain: string; from: number; to: number }[]
  risks: SpecRisk[]
  /** What a publish of this proposal needs (absent on a CI comparison). */
  publish?: { blocked: string[]; needs_reason: boolean }
}

export interface SpecVersionInfo {
  version: number
  source: 'file' | 'ui' | 'api' | 'restore'
  reason: string
  created_by: string
  created_at: string
  sha256: string
  summary: Partial<{ gains: number; losses: number; moved: number; baselines_changed: number }>
  restored_from: number | null
  yaml?: string
}

export interface LiveSpec {
  tenant: string
  sla_minutes: number
  leaver_sla_minutes?: number
  mover_overlap_minutes?: number
  yaml: string
  path: string
  version: SpecVersionInfo | null
  file_differs: boolean
}

export interface PublishResult {
  created: boolean
  version: SpecVersionInfo
}


export type ConditionOp = 'is' | 'is_not' | 'is_one_of' | 'is_not_one_of'

export interface BaselineCondition {
  attribute: string
  op: ConditionOp
  value: string | string[]
}

export interface BaselineGrant {
  app: string
  group: string
  role?: string
  path?: string
  binding?: string
  scope?: string
  /** D3: Workforce Identity Federation pool id and the group value it maps. */
  pool?: string
  principal_group?: string
}

export interface BaselineRow {
  id: string
  when: string
  grant: BaselineGrant[]
  spec_version: number | null
  /** null: the expression does not fit the structured view (YAML only). */
  conditions: BaselineCondition[] | null
  people: number
  open_findings: number
}

export interface BaselinesResponse {
  spec_version: number | null
  baselines: BaselineRow[]
}

/** #61: attribute names from the identity provider's profile schema. */
export interface AttributeList {
  names: string[]
  read_at: string | null
  /** The connector that read them, for example "okta". */
  source: string | null
  /** The last read failed: the vendor's status and error. */
  error: string | null
  /** A list was read at least once: publishing checks names against it. */
  known: boolean
}

export interface BaselineMatch {
  valid: boolean
  error: string | null
  count: number | null
  people: string[]
  attributes: Record<string, string[]>
}

export interface DiscoveredUser {
  email: string
  name: string
}

export interface DiscoveredGrant {
  app: string
  group: string
  role: string
  confidence: number
  matched_count: number
  cohort_size: number
  missing_users: DiscoveredUser[]
  outlier_users: DiscoveredUser[]
}

export interface DiscoveredBaseline {
  id: string
  when: string
  cohort_size: number
  confidence: number
  already_covered: boolean
  grants: DiscoveredGrant[]
  yaml_snippet: string
}

export interface DiscoverBaselinesResponse {
  candidates: DiscoveredBaseline[]
  summary: {
    active_people: number
    total_candidates: number
    uncovered_candidates: number
  }
}

/** First-run setup checklist (design critique, Later 13). */
export interface SetupPlugin {
  id: string
  label: string
  description: string
  apps: string[]
  needs: string[]
  optional: string[]
  enabled?: boolean
}

export interface SetupStep {
  key: 'hris' | 'directory' | 'apps' | 'baselines'
  necessary: boolean
  done: boolean
  choices?: SetupPlugin[]
  enabled?: string[]
  blocked?: boolean
  apps_used?: string[]
  apps_missing?: string[]
  baselines?: number
  path?: string
  reviewed_by?: string | null
  count?: number
}

export interface SetupState {
  steps: SetupStep[]
  done: number
  total: number
  necessary_open: number
  connectors: number
  passes: number
  /** M5: the identity provider's name ("" when none is connected). */
  idp_name?: string
}

/** An option of the person and team picker (design critique, Later 14). */
