// One written label for every value the API sends. The UI never shows a raw
// value (`stale_access`, `verified_at_app`, lowercase `gcp`) and never builds
// a label with titleCase(). All labels are ASD-STE100 English.

import { formatDateTime } from './format'
import { idpName, idpTitle, theIdp } from './idp'
import { TOOL_NAMES, toolForApp } from './tools'

export const RESULT: Record<string, string> = {
  // Option B (GLOSSARY): Passing / Failing in lists; detail words (Missing, Not removed) on detail pages.
  conformant: 'Passing',
  drifted: 'Failing',
  unverifiable: 'Not provable',
  problems: 'Problems',
}

/** Proof levels. One name for the top level everywhere: "Proven at the app". */
export const PROOF: Record<string, string> = {
  verified_at_app: 'Proven at the app',
  app_presence: 'Account only',
  config_and_logs: 'Configuration and logs',
  get idp_signals_only() {
    return `${idpTitle()} only`
  },
  unverifiable: 'Not provable',
}

export const PHASE: Record<string, string> = {
  stuck: 'Past the SLA',
  transient: 'Inside the SLA',
  no_sla: 'Not provable',
}

/** Finding kinds: what kind of problem, never the phase. */
export const FINDING_KIND: Record<string, string> = {
  systemic: 'Push failure',
  config: 'Configuration',
  get 'out-of-band'() {
    return `Changed outside ${theIdp()}`
  },
  transient: 'Access not there yet',
  stuck: 'Access missing',
  retained_access: 'Access after the exit',
  stale_access: 'Old access',
  get unmanaged_account() {
    return `Account not in ${theIdp()}`
  },
  unexplained_member: 'No baseline expects this member',
  get directory_config() {
    return `${idpTitle()} configuration`
  },
  connector_stale: 'No successful read',
}

export const REGION: Record<string, string> = {
  systemic: 'Affects the group',
  config: 'Configuration',
  get 'out-of-band'() {
    return `Changed outside ${theIdp()}`
  },
}

export const SEVERITY: Record<string, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
}

export const STATUS: Record<string, string> = {
  open: 'Open',
  acknowledged: 'Acknowledged',
  muted: 'Muted',
  accepted: 'Accepted',
  closed: 'Closed',
  all: 'All',
  succeeded: 'Succeeded',
  running: 'Running',
  failed: 'Failed',
  operational: 'Operational',
  degraded: 'Degraded',
  outage: 'Outage',
  unknown: 'Unknown',
  idle: 'No incident',
  active: 'Active',
  expired: 'Expired',
  scheduled: 'Scheduled',
  ended: 'Ended',
  revoked: 'Revoked',
  queued: 'Queued',
  sent: 'Sent',
  dropped: 'Dropped',
}

export const ACCOUNT_STATUS: Record<string, string> = {
  active: 'Active',
  suspended: 'Suspended',
  archived: 'Archived',
  deactivated: 'Deactivated',
  deleted: 'Deleted',
  deprovisioned: 'Deprovisioned',
  staged: 'Staged',
  provisioned: 'Provisioned',
  locked_out: 'Locked out',
  recovery: 'Recovery',
  password_expired: 'Password expired',
}

export const ROLE: Record<string, string> = {
  viewer: 'Viewer',
  responder: 'Responder',
  operator: 'Operator',
  auditor: 'Auditor',
  connector_admin: 'Integration admin',
  tenant_admin: 'Administrator',
}

export const PRINCIPAL_KIND: Record<string, string> = {
  session: 'Signed-in session',
  api_token: 'API token',
  static: 'Static API token',
  anonymous: 'No sign-in (open API)',
}

export const USER_SOURCE: Record<string, string> = { local: 'Local account', oidc: 'Single sign-on' }
export const AUTH_MODE: Record<string, string> = { legacy: 'Open API (legacy)', team: 'Team sign-in' }
export const TIER: Record<string, string> = { fast: 'Fast', medium: 'Medium', full: 'Full' }
export const IMPACT: Record<string, string> = {
  minor: 'Minor',
  major: 'Major',
  critical: 'Critical',
  maintenance: 'Maintenance',
  none: 'No',
  unknown: 'Unknown',
}
export const RISK_LEVEL: Record<string, string> = { high: 'High', medium: 'Medium', low: 'Low' }
export const CHECK_STATE: Record<string, string> = {
  ok: 'OK',
  error: 'Error',
  unavailable: 'Not available',
  skipped: 'Skipped',
  degraded: 'Degraded',
  unknown: 'Unknown',
}

/** Steps of a chain, by hop kind. */
export const STEP: Record<string, string> = {
  hr_attribute: 'Profile attributes',
  get idp_profile() {
    return `${idpTitle()} profile`
  },
  rule: 'Rule',
  get idp_group() {
    return `${idpTitle()} group`
  },
  push: 'Push channel',
  app_state: 'App state',
  app_presence: 'App account',
  app_group: 'App group',
  scim: 'SCIM group',
  usergroup: 'User group',
  group_expansion: 'Group membership',
  google_group: 'Google group',
  iam_binding: 'IAM binding',
  effective_access: 'Effective access',
  federation: 'Federation',
  federation_session: 'Federation session',
  federation_config: 'Federation setup',
  usage: 'Last use',
  residual: 'Tokens after the exit',
  evidence: 'Evidence',
  connector_reads: 'Integration reads',
  account_list: 'Account list',
}

const MAPS = {
  result: RESULT,
  proof: PROOF,
  verification: PROOF,
  phase: PHASE,
  kind: FINDING_KIND,
  region: REGION,
  severity: SEVERITY,
  status: STATUS,
  account: ACCOUNT_STATUS,
  role: ROLE,
  principal: PRINCIPAL_KIND,
  source: USER_SOURCE,
  auth: AUTH_MODE,
  tier: TIER,
  impact: IMPACT,
  risk: RISK_LEVEL,
  check: CHECK_STATE,
  step: STEP,
} as const

export type LabelKind = keyof typeof MAPS

/**
 * The written label of a value. An unknown value (a new enum the UI does not
 * know yet) shows as a plain phrase, not as `snake_case`.
 */
export function label(kind: LabelKind, value: string | null | undefined): string {
  if (!value) return ''
  const map: Record<string, string> = MAPS[kind]
  if (map[value]) return map[value]
  const phrase = value.replace(/[_-]+/g, ' ').trim()
  return phrase.charAt(0).toUpperCase() + phrase.slice(1)
}

/** Display name of an app or vendor: "Google Workspace", never `workspace`. */
export function appLabel(app: string | null | undefined): string {
  if (!app) return ''
  const tool = toolForApp(app)
  if (tool !== 'generic') return TOOL_NAMES[tool]
  if (app === 'idp') return idpName() || 'Identity provider'
  return app.charAt(0).toUpperCase() + app.slice(1)
}

const IRREGULAR: Record<string, string> = { person: 'people', member: 'members', root_cause: 'root causes' }

/** "1 grant", "2 grants", "1 person", "3 people". */
export function plural(count: number, singular: string, pluralForm?: string): string {
  const many = pluralForm ?? IRREGULAR[singular] ?? `${singular}s`
  return `${count} ${count === 1 ? singular : many}`
}

/** Percentages: no decimals, everywhere. */
export function pct(part: number, total: number): string {
  if (!total) return '—'
  return `${Math.round((100 * part) / total)}%`
}

/** M5: a baseline's name; never the raw `no-baseline`. */
export function baselineName(id: string | null | undefined): string {
  if (!id) return ''
  return id === 'no-baseline' ? 'No baseline' : id
}

const RISK_ENUM_REWRITES: [RegExp, string][] = [
  [/\bwhoCanJoin\s+ALL_IN_DOMAIN_CAN_JOIN\b/gi, 'Anyone in the domain can join without approval.'],
  [/\bwhoCanJoin\s+ANYONE_CAN_JOIN\b/gi, 'Anyone can join without approval.'],
  [/\bwhoCanJoin\s+INVITED_CAN_JOIN\b/gi, 'Only invited users can join.'],
]

const ISO_TIMESTAMP_RE = /\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b/g

/** Format raw ISO timestamps and enum tokens in risk summaries through format.ts and labels.ts. */
export function formatRiskLine(text: string): string {
  let out = text
  for (const [pattern, replacement] of RISK_ENUM_REWRITES) {
    out = out.replace(pattern, replacement)
  }
  out = out.replace(ISO_TIMESTAMP_RE, (iso) => formatDateTime(iso))
  return out
}

export function grantState(
  grant: { result: string; phase?: string | null },
  withinLabel = 'Inside the SLA',
  overLabel = 'Past the SLA',
): { label: string; tone: string } {
  if (grant.result === 'drifted') {
    return grant.phase === 'stuck' ? { label: overLabel, tone: 'bad' } : { label: withinLabel, tone: 'warn' }
  }
  if (grant.result === 'unverifiable') return { label: 'Not provable', tone: 'unk' }
  return { label: 'Removed', tone: 'ok' }
}
