import { label as labelOf } from '../labels'

type ChipKind =
  | 'result'
  | 'hop'
  | 'status'
  | 'phase'
  | 'verification'

const CLASSES: Record<ChipKind, Record<string, string>> = {
  result: { conformant: 'ok', drifted: 'bad', unverifiable: 'unk' },
  hop: { ok: 'ok', drift: 'bad', warn: 'warn', unk: 'unk' },
  status: {
    open: 'bad',
    acknowledged: 'warn',
    muted: 'unk',
    accepted: 'unk',
    closed: 'ok',
    succeeded: 'ok',
    running: 'warn',
    failed: 'bad',
    operational: 'ok',
    degraded: 'warn',
    outage: 'bad',
    unknown: 'neutral',
    idle: 'neutral',
    // Alert deliveries.
    opened: 'bad',
    escalated: 'warn',
    resolved: 'ok',
    test: 'neutral',
  },
  phase: { transient: 'warn', stuck: 'bad', no_sla: 'neutral' },
  verification: {
    verified_at_app: 'info',
    app_presence: 'warn',
    config_and_logs: 'neutral',
  },
}

interface StatusChipProps {
  kind: ChipKind
  value: string | null | undefined
  label?: string
}

export function StatusChip({ kind, value, label }: StatusChipProps) {
  if (!value) return null
  const className = CLASSES[kind][value] ?? 'neutral'
  if (kind === 'verification') {
    const tone = value === 'verified_at_app' ? 'info' : 'neutral'
    return (
      <span className={`pill ${tone}`}>
        {value === 'verified_at_app' && <span className="pill-dot" aria-hidden="true" />}
        {label ?? labelOf(kind, value)}
      </span>
    )
  }
  return (
    <span className={`chip ${className}`}>{label ?? labelOf(kind === 'hop' ? 'check' : kind, value)}</span>
  )
}

interface TestStatusPillProps {
  status?: string | null
  phase?: string | null
  result?: string | null
}

/** Unified v4 status pill: green Passing, red Failing (past SLA), amber Failing (inside/no SLA). */
export function TestStatusPill({ status, phase, result }: TestStatusPillProps) {
  const passing = status === 'closed' || result === 'conformant'
  const tone = passing ? 'ok' : phase === 'stuck' ? 'bad' : 'warn'
  return (
    <span className={`pill ${tone}`}>
      <span className="pill-dot" aria-hidden="true" />
      {passing ? 'Passing' : 'Failing'}
    </span>
  )
}
