import { formatAge } from '../format'
import { label as labelOf } from '../labels'
import { StatusPill, type StatusTone } from './StatusPill'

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
  const className = (CLASSES[kind][value] ?? 'neutral') as StatusTone
  if (kind === 'verification') {
    const tone: StatusTone = value === 'verified_at_app' ? 'info' : 'neutral'
    return <StatusPill tone={tone} label={label ?? labelOf(kind, value)} dot={value === 'verified_at_app'} />
  }
  return <StatusPill tone={className} label={label ?? labelOf(kind === 'hop' ? 'check' : kind, value)} />
}

interface TestStatusPillProps {
  status?: string | null
  phase?: string | null
  result?: string | null
  overdueMinutes?: number | null
}

/** Unified test status pill: Passing, Pending (within SLA, no countdown), or Failing for Xh Ym (past SLA). */
export function TestStatusPill({ status, phase, result, overdueMinutes }: TestStatusPillProps) {
  if (status === 'deactivated') {
    return <StatusPill tone="neutral" label="Deactivated" />
  }
  if (status === 'not_provable' || result === 'unverifiable') {
    return <StatusPill tone="neutral" label="Not provable" />
  }
  if (status === 'closed' || status === 'passing' || result === 'conformant') {
    return <StatusPill tone="ok" label="Passing" />
  }
  if (status === 'pending' || phase === 'transient') {
    return <StatusPill tone="warn" label="Pending" />
  }
  const overdueLabel =
    overdueMinutes != null && overdueMinutes > 0 ? `Failing for ${formatAge(overdueMinutes)}` : 'Failing'
  return <StatusPill tone="bad" label={overdueLabel} />
}
