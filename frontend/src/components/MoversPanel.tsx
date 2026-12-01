import { appLabel as appName, baselineName, grantState } from '../labels'
import { useEffect, useState } from 'react'
import { StateFilter } from './StateFilter'
import { api, errorMessage } from '../api'
import { formatDateTime, formatRelative } from '../format'
import { toolForApp } from '../tools'
import type { LeaverState, MoversResponse } from '../types'
import { ToolIcon } from './ToolIcon'
import { EmptyState } from './EmptyState'

const STATE: Record<LeaverState, { label: string; tone: string }> = {
  access_remains: { label: 'Old access remains', tone: 'bad' },
  not_proven: { label: 'Removal not proven', tone: 'unk' },
  exit_verified: { label: 'Old access removed', tone: 'ok' },
  nothing_to_check: { label: 'Nothing to check', tone: 'neutral' },
}

interface MoversPanelProps {
  version: number
  onOpenGrant: (id: string) => void
}

/** Baseline Watch: people whose attributes changed, and proof that their old access is gone. */
export function MoversPanel({ version, onOpenGrant }: MoversPanelProps) {
  const [data, setData] = useState<MoversResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  // M10 (P8): the counts are a filter above the list.
  const [state, setState] = useState('all')

  useEffect(() => {
    let cancelled = false
    api
      .movers()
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
  if (!data) return <div className="panel-state">Loading movers…</div>

  const count = (key: LeaverState) => data.counts[key] ?? 0

  const all_items = data.movers
  const shown = state === 'all' ? all_items : all_items.filter((item) => item.state === state)

  return (
    <div className="leavers">
      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Movers</h2>
          <span className="card-sub">
            When a person no longer matches a baseline, the access of that baseline must go. Access and Issues
            check their new access. Findings also lists old access that remains.
          </span>
          <span className="count">{data.movers.length}</span>
        </div>
        <div className="state-bar">
          <StateFilter
            label="State"
            value={state}
            onChange={setState}
            options={[
            { value: 'all', label: 'All', count: all_items.length },
            { value: 'access_remains', label: 'Old access remains', count: count('access_remains') },
            { value: 'not_proven', label: 'Removal not proven', count: count('not_proven') },
            { value: 'exit_verified', label: 'Old access removed', count: count('exit_verified') },
            ]}
          />
        </div>
        {data.movers.length === 0 ? (
          <EmptyState filtered="No person changed baselines in the watch window." />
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
                <p className="leaver-meta" title={formatDateTime(item.moved_at)}>
                  Moved {formatRelative(item.moved_at)} · from {item.from_baselines.join(', ')}
                  {item.now_baselines.length > 0 ? ` to ${item.now_baselines.join(', ')}` : ' to no baseline'}
                </p>
                <ul className="leaver-grants">
                  {item.grants.map((grant) => {
                    const state = grantState(grant, 'Inside the overlap', 'Past the overlap')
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
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
