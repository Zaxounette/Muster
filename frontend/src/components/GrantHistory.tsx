import { formatDateTime } from '../format'
import type { GrantPeriod } from '../types'
import { StatusChip } from './StatusChip'
import { StatusPill } from './StatusPill'
import { label } from '../labels'
import { safeHttpUrl } from '../url'

const RESULT_CLASS: Record<string, string> = {
  conformant: 'ok',
  drifted: 'bad',
  unverifiable: 'unk',
  outage: 'outage',
}

const VALUE_LABELS: Record<string, string> = {
  conformant: 'Passing',
  drifted: 'Failing',
  unverifiable: 'Not provable',
  transient: 'Pending',
  stuck: 'Overdue',
  no_sla: 'No grace window',
  ok: 'Passing',
  drift: 'Failing',
  warn: 'Warning',
  unk: 'Unknown',
  none: 'None',
}

function outcomeLabel(period: GrantPeriod): string {
  return period.outcome === 'outage' ? 'Vendor outage' : label('result', period.result)
}

/** What the vendor incident did to this period, in plain words. */
function OutageNote({ period }: { period: GrantPeriod }) {
  const outage = period.outage
  if (!outage) return null
  const incident = (
    <>
      {safeHttpUrl(outage.url) ? (
        <a href={safeHttpUrl(outage.url)!} target="_blank" rel="noreferrer">
          {outage.title}
        </a>
      ) : (
        outage.title
      )}{' '}
      ({outage.impact} impact)
    </>
  )
  return (
    <p className="history-outage">
      {period.outage_effect === 'outage' ? (
        <>
          The vendor reported an incident: {incident}. This app could not be read during this
          period. This is not a failure of the access chain.
        </>
      ) : (
        <>
          The vendor had an incident: {incident}. It stopped one read. The other failure in this
          period is not related to the incident.
        </>
      )}
    </p>
  )
}

function fieldLabel(field: string): string {
  if (field === 'result') return 'Status'
  if (field === 'phase') return 'Window state'
  if (field === 'verification') return 'Proof'
  if (field.startsWith('hop:')) return `${label('step', field.slice(4))} step`
  return label('step', field)
}

function humanizeValue(field: string, value: string | null): string {
  if (!value) return 'None'
  if (field === 'verification') return label('verification', value)
  return VALUE_LABELS[value] ?? value
}

function changeText(period: GrantPeriod): string | null {
  if (period.changes.length === 0) return null
  return period.changes
    .map((change) => `${fieldLabel(change.field)}: ${humanizeValue(change.field, change.from)} → ${humanizeValue(change.field, change.to)}`)
    .join(' · ')
}

interface GrantHistoryProps {
  /** Newest first, as the API returns it. */
  history: GrantPeriod[]
  total: number
  since: string | null
}

export function GrantHistory({ history, total, since }: GrantHistoryProps) {
  if (history.length === 0) {
    return (
      <div className="aside-box">
        <h3>History</h3>
        <p>No history for this access yet. History begins after the next sync.</p>
      </div>
    )
  }

  const oldestFirst = [...history].reverse()
  const span = oldestFirst.reduce((sum, period) => sum + Math.max(period.duration_seconds, 1), 0)

  return (
    <div className="aside-box">
      <h3>
        History{' '}
        <span className="muted">
          · {total} {total === 1 ? 'period' : 'periods'}
        </span>
      </h3>
      <p className="history-sub">
        A new period starts only when the state changes.
        {since ? ` History started ${formatDateTime(since)}.` : ''}
      </p>

      <div className="history-strip" aria-hidden="true">
        {oldestFirst.map((period) => (
          <span
            key={period.id}
            className={`history-seg ${RESULT_CLASS[period.outcome ?? period.result] ?? 'unk'} ${
              period.ongoing ? 'ongoing' : ''
            }`}
            style={{ flexGrow: Math.max(period.duration_seconds, 1) / span }}
            title={`${outcomeLabel(period)} · ${period.duration}`}
          />
        ))}
      </div>

      <ol className="history-list">
        {history.map((period) => {
          const change = changeText(period)
          return (
            <li key={period.id} className="history-row">
              <div className="history-head">
                {period.outcome === 'outage' ? (
                  <StatusPill tone="neutral" label="Vendor outage" />
                ) : (
                  <StatusChip kind="result" value={period.result} />
                )}
                {period.phase && <StatusChip kind="phase" value={period.phase} />}
                <strong className="history-duration">
                  {period.duration}
                  {period.ongoing ? ' so far' : ''}
                </strong>
              </div>
              <p className="history-when">
                {period.ongoing
                  ? `Since ${formatDateTime(period.first_seen_at)}`
                  : `From ${formatDateTime(period.first_seen_at)} to ${formatDateTime(period.ended_at)}`}
                {' · '}
                {period.runs} {period.runs === 1 ? 'run' : 'runs'} confirmed this state
              </p>
              <OutageNote period={period} />
              {change && <p className="history-change">Change: {change}</p>}
              {period.end_reason === 'withdrawn' && (
                <p className="history-change">The baseline did not expect this access after this period.</p>
              )}
            </li>
          )
        })}
      </ol>
      {total > history.length && (
        <p className="history-sub">The drawer shows the last {history.length} periods. The evidence pack has all.</p>
      )}
    </div>
  )
}
