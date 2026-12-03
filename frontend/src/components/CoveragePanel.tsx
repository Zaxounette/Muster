import { idpTitle, theIdp } from '../idp'
import { useEffect, useState } from 'react'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { api, errorMessage } from '../api'
import { getSlot } from '../extensions'
import { toolForApp } from '../tools'
import type {
  CoverageActor,
  CoverageBacklogItem,
  CoverageLevel,
  CoverageReport,
} from '../types'
import { SelectFilter } from './SelectFilter'
import { ToolIcon } from './ToolIcon'
import { appLabel as appName, plural } from '../labels'
import { EmptyState } from './EmptyState'
import { ErrorBox } from './ErrorBox'

const LEVELS: { key: CoverageLevel; label: string; hint: string }[] = [
  { key: 'verified_at_app', label: 'Proven at the app', hint: 'The app confirms the membership or binding.' },
  { key: 'app_presence', label: 'Account only', hint: 'The app confirms the account, not the group.' },
  { key: 'config_and_logs', label: 'Configuration and logs', hint: 'Configuration and logs agree. The app is not read.' },
  {
    key: 'idp_signals_only',
    get label() {
      return `${idpTitle()} only`
    },
    get hint() {
      return `Only ${theIdp()} signals are visible.`
    },
  },
  { key: 'unverifiable', label: 'Not provable', hint: 'No available read can prove this access.' },
]

const ACTORS: Record<CoverageActor, string> = {
  connector: 'Your integration',
  vendor: 'Vendor incident',
  configuration: 'Your configuration',
  plan: 'Your plan',
  product: 'Product limit',
}

function share(part: number, total: number): string {
  return total ? `${Math.round((100 * part) / total)}%` : '0%'
}

interface CoveragePanelProps {
  version: number
  onOpenGrant: (id: string) => void
  onOpenConnections?: () => void
  canManageConnectors?: boolean
  hasFeature?: (feature: string) => boolean
  onNotify?: (kind: 'ok' | 'error', text: string) => void
}

type Hover = { app: string; level: CoverageLevel; left: number } | null

/**
 * How strongly each access is proven, and what to do to prove it better.
 * Coverage is not conformance: a weak level is not an issue.
 */
export function CoveragePanel({
  version,
  onOpenGrant,
  onOpenConnections,
  canManageConnectors = false,
  hasFeature = () => false,
  onNotify,
}: CoveragePanelProps) {
  const [reportTab, setReportTab] = useState<'coverage' | 'audit-pack'>('coverage')
  const [app, setApp] = useState('all')
  const [view, setView] = useState<'chart' | 'table'>('chart')
  const [hover, setHover] = useState<Hover>(null)
  const [data, setData] = useState<CoverageReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let cancelled = false
    api
      .coverage({ app: app === 'all' ? undefined : app, days: 30 })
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

  // The app list must not shrink when a filter is set, so keep the first full list.
  const [apps, setApps] = useState<string[]>([])
  if (data && app === 'all' && apps.join() !== data.by_app.map((a) => a.app).join()) {
    setApps(data.by_app.map((a) => a.app))
  }

  const auditPackSlot = hasFeature('audit_packs') ? getSlot('reports_audit_pack') : null

  if (auditPackSlot && reportTab === 'audit-pack') {
    return (
      <div className="coverage">
        <div className="view-switch">
          <SegmentedControl
            aria-label="Report view"
            className="seg"
            value={reportTab}
            onValueChange={(next) => {
              if (next) setReportTab(next as 'coverage' | 'audit-pack')
            }}
          >
            <SegmentedControlIndicator className="seg-indicator" />
            <SegmentedControlItem
              value="coverage"
              className="seg-item"
              onClick={() => setReportTab('coverage')}
            >
              Proof strength
            </SegmentedControlItem>
            <SegmentedControlItem
              value="audit-pack"
              className="seg-item"
              onClick={() => setReportTab('audit-pack')}
            >
              Audit pack
            </SegmentedControlItem>
          </SegmentedControl>
        </div>
        {auditPackSlot({ version, onNotify: onNotify ?? (() => undefined) })}
      </div>
    )
  }

  if (error) return <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
  if (!data) return <div className="panel-state">Loading reports…</div>

  const { summary, trend } = data
  const weaker = summary.levels.app_presence + summary.levels.config_and_logs + summary.levels.idp_signals_only
  const totalAccess = summary.levels.verified_at_app + weaker + summary.levels.unverifiable
  const first = trend[0]
  const firstShare = first && first.total ? (100 * first.verified_at_app) / first.total : null
  const delta = firstShare === null ? null : Math.round(summary.verified_share - firstShare)
  const actionable = data.backlog.filter(
    (item) => item.actor !== 'product' && !/^no action now\b/i.test(item.next_step.trim()),
  )
  const productLimits = data.backlog.filter((item) => item.actor === 'product')
  const provenPct = totalAccess ? Math.round((100 * summary.levels.verified_at_app) / totalAccess) : 0
  const weakerPct = totalAccess ? Math.round((100 * weaker) / totalAccess) : 0

  return (
    <div className="coverage">
      {auditPackSlot && (
        <div className="view-switch">
          <SegmentedControl
            aria-label="Report view"
            className="seg"
            value={reportTab}
            onValueChange={(next) => {
              if (next) setReportTab(next as 'coverage' | 'audit-pack')
            }}
          >
            <SegmentedControlIndicator className="seg-indicator" />
            <SegmentedControlItem
              value="coverage"
              className="seg-item"
              onClick={() => setReportTab('coverage')}
            >
              Proof strength
            </SegmentedControlItem>
            <SegmentedControlItem
              value="audit-pack"
              className="seg-item"
              onClick={() => setReportTab('audit-pack')}
            >
              Audit pack
            </SegmentedControlItem>
          </SegmentedControl>
        </div>
      )}
      <div className="toolbar">
        <SelectFilter
          label="App"
          value={app}
          options={[
            { value: 'all', label: 'All apps' },
            ...apps.map((a) => ({ value: a, label: appName(a) })),
          ]}
          onChange={setApp}
        />
      </div>

      <div className="kpis" role="region" aria-label="Proof strength summary">
        <div className="card kpi">
          <div className="kpi-label">Proven at the app</div>
          <div className="kpi-value info">
            {Math.round(summary.verified_share)}%
            {delta !== null && delta !== 0 && (
              <span className="kpi-delta">
                {delta > 0 ? ` +${delta} pts` : ` −${Math.abs(delta)} pts`}
              </span>
            )}
          </div>
          <div className="prop-bar" aria-hidden="true">
            <span className="cov-proven" style={{ width: `${provenPct}%` }} />
            <span className="cov-weaker" style={{ width: `${weakerPct}%` }} />
          </div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Weaker proof</div>
          <div className="kpi-value">{weaker}</div>
          <div className="kpi-sub">Configuration &amp; logs or account only</div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Not provable</div>
          <div className="kpi-value">{summary.levels.unverifiable}</div>
          <div className="kpi-sub">Needs opt-in credential or plan</div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Items to improve</div>
          <div className="kpi-value">{actionable.length + productLimits.length}</div>
          <div className="kpi-sub">
            {actionable.length} actionable · {productLimits.length} product limits
          </div>
        </div>
      </div>

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Proof level by app</h2>
          <span className="card-sub">Access breakdown by verification level. Lower levels reflect read scope, not issues.</span>
          <SegmentedControl
            aria-label="View"
            className="seg"
            value={view}
            onValueChange={(next) => {
              if (next === 'chart' || next === 'table') setView(next)
            }}
          >
            <SegmentedControlIndicator className="seg-indicator" />
            <SegmentedControlItem
              value="chart"
              className="seg-item"
              onClick={() => setView('chart')}
            >
              Chart
            </SegmentedControlItem>
            <SegmentedControlItem
              value="table"
              className="seg-item"
              onClick={() => setView('table')}
            >
              Table
            </SegmentedControlItem>
          </SegmentedControl>
        </div>

        <ul className="cov-legend" aria-label="Levels">
          {LEVELS.map((level) => (
            <li key={level.key}>
              <span className={`cov-swatch lvl-${level.key}`} aria-hidden="true" />
              {level.label}
            </li>
          ))}
        </ul>

        {view === 'chart' ? (
          <div className="cov-bars">
            {data.by_app.map((row) => (
              <div key={row.app} className="cov-bar-row">
                <span className="cov-app">
                  <ToolIcon tool={toolForApp(row.app)} size={16} />
                  {appName(row.app)}
                </span>
                <div className="cov-bar" onMouseLeave={() => setHover(null)}>
                  {(() => {
                    let offset = 0
                    return LEVELS.filter((l) => row.levels[l.key] > 0).map((level) => {
                      const width = (100 * row.levels[level.key]) / row.total
                      const left = offset + width / 2
                      offset += width
                      return (
                        <span
                          key={level.key}
                          className={`cov-seg lvl-${level.key}`}
                          style={{ flexGrow: row.levels[level.key] }}
                          tabIndex={0}
                          role="img"
                          aria-label={`${appName(row.app)}: ${level.label}, ${row.levels[level.key]} of ${row.total}`}
                          onMouseEnter={() => setHover({ app: row.app, level: level.key, left })}
                          onFocus={() => setHover({ app: row.app, level: level.key, left })}
                          onBlur={() => setHover(null)}
                        />
                      )
                    })
                  })()}
                  {hover && hover.app === row.app && (
                    <div className="cov-tip" role="tooltip" style={{ left: `${hover.left}%` }}>
                      <strong>{LEVELS.find((l) => l.key === hover.level)?.label ?? ''}</strong>
                      <span>
                        {row.levels[hover.level]} of {plural(row.total, 'access', 'access items')} (
                        {share(row.levels[hover.level], row.total)})
                      </span>
                    </div>
                  )}
                </div>
                <span className="cov-total">
                  {share(row.levels.verified_at_app, row.total)} proven
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>App</th>
                  {LEVELS.map((l) => (
                    <th key={l.key} className="num" title={l.hint}>{l.label}</th>
                  ))}
                  <th className="num">Total</th>
                </tr>
              </thead>
              <tbody>
                {data.by_app.map((row) => (
                  <tr key={row.app}>
                    <td>
                      <span className="tool-cell">
                        <ToolIcon tool={toolForApp(row.app)} size={16} />
                        <span>{appName(row.app)}</span>
                      </span>
                    </td>
                    {LEVELS.map((l) => (
                      <td key={l.key} className="num">{row.levels[l.key]}</td>
                    ))}
                    <td className="num">{row.total}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <BacklogCard
        title="Actionable improvements"
        sub="Steps to prove more access directly at each app."
        empty="All declared integrations and plans are fully covered."
        items={actionable}
        grants={actionable.reduce((s, i) => s + i.grants, 0)}
        onOpenGrant={onOpenGrant}
        onOpenConnections={canManageConnectors ? onOpenConnections : undefined}
      />

      {productLimits.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Product limits (informational)</h2>
            <span className="count">{productLimits.length}</span>
          </div>
          <p className="card-pad hint">
            {productLimits
              .map((item) => `${item.label} (${plural(item.grants, 'access', 'access items')} · ${plural(item.people, 'user')})`)
              .join(' · ')}
          </p>
        </section>
      )}
    </div>
  )
}

interface BacklogCardProps {
  title: string
  sub: string
  empty: string
  items: CoverageBacklogItem[]
  grants: number
  onOpenGrant: (id: string) => void
  onOpenConnections?: () => void
}

function BacklogCard({ title, sub, empty, items, grants, onOpenGrant, onOpenConnections }: BacklogCardProps) {
  return (
      <section className="card">
        <div className="card-head">
          <h2 className="card-title">{title}</h2>
          <span className="card-sub">{sub}</span>
          <span className="count" title={`${plural(grants, 'access', 'access items')}`}>
            {items.length}
          </span>
        </div>
        {items.length === 0 ? (
          <EmptyState filtered={empty} />
        ) : (
          <ul className="cov-backlog">
            {items.map((item) => (
              <li key={`${item.code}-${item.requirement ?? ''}`} className="cov-item">
                <div className="cov-item-head">
                  <span className="cov-item-title">{item.label}</span>
                  <span className={`cov-actor actor-${item.actor}`}>{ACTORS[item.actor]}</span>
                  <span className="gap-count">
                    {plural(item.grants, 'access', 'access items')} · {plural(item.people, 'user')}
                  </span>
                  <span className="cov-item-apps">
                    {item.apps.map((a) => (
                      <span key={a} className="tool-cell">
                        <ToolIcon tool={toolForApp(a)} size={14} />
                        <span>{appName(a)}</span>
                      </span>
                    ))}
                  </span>
                  {onOpenConnections && (
                    <button type="button" className="btn small push-right" onClick={onOpenConnections}>
                      Open Integrations
                    </button>
                  )}
                </div>
                <p className="cov-why">{item.explanation}</p>
                <p className="cov-next">
                  <span>Next step:</span> {item.next_step}
                </p>
                <div className="cov-examples">
                  {item.examples.map((ex) => (
                    <button
                      key={ex.grant_id}
                      type="button"
                      className="cov-example"
                      onClick={() => onOpenGrant(ex.grant_id)}
                    >
                      {ex.person} · {appName(ex.app)} · {ex.group}
                    </button>
                  ))}
                  {item.grants > item.examples.length && (
                    <span className="cov-more">and {item.grants - item.examples.length} more</span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
  )
}
