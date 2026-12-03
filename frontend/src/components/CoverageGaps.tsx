import { useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { toolForApp } from '../tools'
import type { CoverageGapsResponse } from '../types'
import { appLabel as appName, plural } from '../labels'
import { ErrorBox } from './ErrorBox'
import { ToolIcon } from './ToolIcon'

interface CoverageGapsProps {
  version: number
  /** Show only one app's gaps (e.g. on a connector), or all. */
  app?: string
}

/**
 * Steps that the customer's plan or an opt-in credential does not let us read.
 * These are not findings: nothing is broken, and nobody gets an alert.
 */
export function CoverageGaps({ version, app }: CoverageGapsProps) {
  const [data, setData] = useState<CoverageGapsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let cancelled = false
    api
      .coverageGaps(app)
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
  }, [version, app, reload])

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Coverage gaps</h2>
        <span className="card-sub">
          Steps outside your current plan or credential scope. These are coverage limits, not issues.
        </span>
        <span className="count">{data?.total ?? 0}</span>
      </div>
      {error && <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />}
      {!data && !error && <div className="panel-state">Loading coverage gaps…</div>}
      {data && data.groups.length === 0 && (
        <div className="empty">All declared steps are readable under your current plan.</div>
      )}
      {data && data.groups.length > 0 && (
        <ul className="gap-list">
          {data.groups.map((group) => (
            <li key={`${group.app}-${group.hop.kind}-${group.requirement}`} className="gap-row">
              <span className="gap-icon">
                <ToolIcon tool={toolForApp(group.app)} size={18} />
              </span>
              <div className="gap-main">
                <div className="gap-title">
                  {group.hop.name} in {appName(group.app)}
                  <span className="gap-count">
                    {plural(group.grants, 'access entry', 'access entries')}
                  </span>
                </div>
                <p className="gap-req">To read this step: {group.requirement}</p>
                <p className="gap-who">
                  {group.people.map((person) => person.name).join(', ')}
                  {group.groups.length > 0 && ` · ${group.groups.join(', ')}`}
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
