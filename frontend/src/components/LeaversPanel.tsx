import { useEffect, useState } from 'react'
import { StateFilter } from './StateFilter'
import { api, errorMessage } from '../api'
import { formatDateTime, formatRelative } from '../format'
import { toolForApp } from '../tools'
import type { LeaverItem, LeaverState, LeaversResponse, ResidualItem } from '../types'
import { ToolIcon } from './ToolIcon'
import { appLabel as appName, baselineName, grantState, label } from '../labels'
import { EmptyState } from './EmptyState'

const STATE: Record<LeaverState, { label: string; tone: string }> = {
  access_remains: { label: 'Access remains', tone: 'bad' },
  not_proven: { label: 'Exit not proven', tone: 'unk' },
  exit_verified: { label: 'Exit verified', tone: 'ok' },
  nothing_to_check: { label: 'Nothing to check', tone: 'neutral' },
}

const ORDER: LeaverState[] = ['access_remains', 'not_proven', 'exit_verified', 'nothing_to_check']

const RESIDUAL: Record<ResidualItem['status'], { label: string; tone: string }> = {
  drift: { label: 'Works now', tone: 'bad' },
  warn: { label: 'Revoke needed', tone: 'warn' },
  unk: { label: 'Not read', tone: 'unk' },
  ok: { label: 'None', tone: 'ok' },
}

/**
 * Other ways in after the exit, for example OAuth tokens and app passwords.
 * They never change the exit result: the account decides that. They show so
 * that someone revokes them before a restore makes them work again.
 */
function Residual({ items, onOpenGrant }: { items: ResidualItem[]; onOpenGrant: (id: string) => void }) {
  if (items.length === 0) return null
  return (
    <div className="residual">
      <span className="residual-title">After the exit</span>
      <ul>
        {items.map((item) => {
          const tone = RESIDUAL[item.status]
          return (
            <li key={`${item.grant_id}-${item.name}`}>
              <button type="button" className="residual-row" onClick={() => onOpenGrant(item.grant_id)}>
                <ToolIcon tool={toolForApp(item.app)} size={14} />
                <span className="residual-text">
                  <span>
                    {appName(item.app)} · {item.name}: {item.detail}
                  </span>
                  {item.note && item.status !== 'ok' && <span className="list-sub">{item.note}</span>}
                </span>
                <span className={`chip ${tone.tone}`}>{tone.label}</span>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

interface LeaversPanelProps {
  version: number
  onOpenGrant: (id: string) => void
}

/** Leavers Watch: each person who left, and proof that each access is gone. */
export function LeaversPanel({ version, onOpenGrant }: LeaversPanelProps) {
  const [data, setData] = useState<LeaversResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  // M10 (P8): the counts are a filter above the list.
  const [state, setState] = useState('all')

  useEffect(() => {
    let cancelled = false
    api
      .leavers()
      .then((body) => {
        if (!cancelled) {
          setData(body)
          setError(null)
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [version])

  if (error) return <div className="error-box"><span>{error}</span></div>
  if (!data) return <div className="panel-state">Loading leavers…</div>

  const count = (key: LeaverState) => data.counts[key] ?? 0
  // State, then phase (after the SLA before inside it), then the oldest first.
  const phaseRank = (item: LeaverItem) =>
    item.grants.some((g) => g.result === 'drifted' && g.phase === 'stuck')
      ? 0
      : item.grants.some((g) => g.result === 'drifted')
        ? 1
        : 2
  const sorted = [...data.leavers].sort(
    (a, b) =>
      ORDER.indexOf(a.state) - ORDER.indexOf(b.state) ||
      phaseRank(a) - phaseRank(b) ||
      b.minutes_since_left - a.minutes_since_left,
  )

  const all_items = sorted
  const shown = state === 'all' ? all_items : all_items.filter((item) => item.state === state)

  return (
    <div className="leavers">
      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Leavers</h2>
          <span className="card-sub">
            Verification of former users' access across connected apps. Select an item to inspect its proof.
          </span>
          <span className="count">{data.leavers.length}</span>
        </div>
        <div className="state-bar">
          <StateFilter
            label="State"
            value={state}
            onChange={setState}
            options={[
            { value: 'all', label: 'All', count: all_items.length },
            { value: 'access_remains', label: 'Access remains', count: count('access_remains') },
            { value: 'not_proven', label: 'Exit not proven', count: count('not_proven') },
            { value: 'exit_verified', label: 'Exit verified', count: count('exit_verified') },
            ]}
          />
        </div>
        {sorted.length === 0 ? (
          <EmptyState filtered={`Nobody left in the last ${data.watch_days} days.`} />
        ) : (
          <ul className="leaver-list">
            {shown.map((item) => (
              <li key={item.person.id} className="leaver-row">
                <div className="leaver-head">
                  <div className="leaver-who">
                    <strong>{item.person.name}</strong>
                    <span className="list-sub">{item.person.email}</span>
                  </div>
                  <span className={`chip ${STATE[item.state].tone}`}>{STATE[item.state].label}</span>
                </div>
                <p className="leaver-meta" title={formatDateTime(item.left_at)}>
                  Left {formatRelative(item.left_at)} · {label('account', item.status)}
                  {item.left_at_source === 'observed'
                    ? ' · the directory gave no time; the system uses the first pass that saw the change'
                    : ''}
                </p>
                <ul className="leaver-grants">
                  {item.grants.map((grant) => {
                    const state = grantState(grant)
                    return (
                      <li key={grant.id}>
                        <button type="button" className="leaver-grant" onClick={() => onOpenGrant(grant.id)}>
                          <ToolIcon tool={toolForApp(grant.app)} size={16} />
                          <span className="leaver-grant-text">
                            <span className="leaver-grant-name">
                              {appName(grant.app)} · {grant.group}
                            </span>
                            <span className="leaver-grant-baseline">
                              {grant.chain} · {baselineName(grant.baseline_id)}
                            </span>
                          </span>
                          <span className={`chip ${state.tone}`}>{state.label}</span>
                        </button>
                      </li>
                    )
                  })}
                </ul>
                <Residual items={item.residual} onOpenGrant={onOpenGrant} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
