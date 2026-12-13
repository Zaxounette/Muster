import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, errorMessage } from '../api'
import { getSlot } from '../extensions'
import { formatGraceDuration, formatGraceDurationLong } from '../format'
import { buildPath, inApp, useUrlParam } from '../router'
import { toolForApp } from '../tools'
import type {
  GracePeriodConnectorEntry,
  GracePeriodCoreEntry,
  GracePeriodsResponse,
  GracePeriodTestRef,
  UnifiedTestRow,
} from '../types'
import { ErrorBox } from './ErrorBox'
import { TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'

interface GracePeriodsPanelProps {
  version?: number
  canWrite?: boolean
  hasFeature?: (feature: string) => boolean
  onNotify?: (kind: 'ok' | 'error', text: string) => void
  onSaved?: () => void
  onOpenTest?: (groupId: string) => void
}

type SelectedPolicy =
  | { kind: 'core'; entry: GracePeriodCoreEntry }
  | { kind: 'connector'; entry: GracePeriodConnectorEntry }

function CoreGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
      <circle cx="8" cy="8" r="6" />
      <path d="M8 4.8V8l2.2 1.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function testTargetId(test: GracePeriodTestRef): string {
  if (test.detail_route?.startsWith('/rc/')) return test.detail_route.slice(4)
  return test.display_id || test.id
}

export function GracePeriodsPanel({
  version = 0,
  canWrite = false,
  hasFeature = () => false,
  onNotify = () => undefined,
  onSaved = () => undefined,
  onOpenTest,
}: GracePeriodsPanelProps) {
  const [focusParam, setFocusParam] = useUrlParam('focus', '')
  const [fromParam] = useUrlParam('from', '')

  const [data, setData] = useState<GracePeriodsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    api
      .gracePeriods(controller.signal)
      .then((body) => {
        if (!controller.signal.aborted) {
          setData(body)
          setError(null)
        }
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(err))
      })
    return () => controller.abort()
  }, [version, reload])

  const handleSaved = useCallback(() => {
    setReload((n) => n + 1)
    onSaved()
  }, [onSaved])

  const coreItems = useMemo(
    () => (data?.core ?? []).filter((c) => c.key === 'active' || c.key === 'leaver'),
    [data],
  )
  const connectorItems = useMemo(() => data?.connectors ?? [], [data])

  const selected: SelectedPolicy | null = useMemo(() => {
    if (!data) return null
    if (focusParam) {
      const coreMatch = coreItems.find((c) => c.key === focusParam)
      if (coreMatch) return { kind: 'core', entry: coreMatch }
      const connMatch = connectorItems.find((c) => c.key === focusParam)
      if (connMatch) return { kind: 'connector', entry: connMatch }
    }
    if (coreItems.length > 0) return { kind: 'core', entry: coreItems[0] }
    if (connectorItems.length > 0) return { kind: 'connector', entry: connectorItems[0] }
    return null
  }, [data, focusParam, coreItems, connectorItems])

  const fromTest = useMemo(() => {
    if (!fromParam || !data) return null
    const allTests = [
      ...coreItems.flatMap((c) => c.tests),
      ...connectorItems.flatMap((c) => c.tests),
    ]
    return (
      allTests.find(
        (t) =>
          t.id === fromParam ||
          t.display_id === fromParam ||
          String(t.test_number) === fromParam ||
          testTargetId(t) === fromParam,
      ) ?? null
    )
  }, [fromParam, data, coreItems, connectorItems])

  if (error && !data) {
    return <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
  }

  if (!data || !selected) {
    return <div className="panel-state">Loading grace period settings…</div>
  }

  const isCore = selected.kind === 'core'
  const effectiveMinutes = isCore ? selected.entry.minutes : selected.entry.effective_minutes
  const shortDuration = formatGraceDuration(effectiveMinutes)
  const longDuration = formatGraceDurationLong(effectiveMinutes)
  const maxScale = isCore ? 48 * 60 : 24 * 60
  const pendingPct =
    effectiveMinutes <= 0
      ? 0
      : Math.min(82, Math.max(10, Math.round((effectiveMinutes / maxScale) * 76)))

  const policyDescription =
    isCore && selected.entry.key === 'active'
      ? 'Default grace period before active access drift becomes failing on connectors without a dedicated override.'
      : isCore && selected.entry.key === 'leaver'
        ? 'Grace period before departed users retaining access become failing across all connectors.'
        : !isCore
          ? `Grace period before active access drift on ${selected.entry.label} becomes failing${selected.entry.inherits_default ? ' (currently inherits the Active access default)' : ''}.${
              selected.entry.floor_minutes != null && selected.entry.floor_minutes > 0
                ? ` Bounded by a ${formatGraceDuration(selected.entry.floor_minutes)} calibrated floor.`
                : ''
            }`
          : ''

  const editorSlot = hasFeature('custom_slas') ? getSlot('grace_periods_editor') : null
  const fromHref = fromParam ? buildPath(null, 'findings', fromParam) : null

  return (
    <div className="gp-page">
      {fromParam && fromHref && onOpenTest && (
        <nav className="rcp-crumb" aria-label="Breadcrumb">
          <a href={fromHref} onClick={inApp(() => onOpenTest(fromParam))}>
            ← Back to {fromTest ? fromTest.title : `Test ${fromParam}`}
          </a>
          <span aria-hidden="true">·</span>
          <span>Settings / Grace Period Settings</span>
        </nav>
      )}

      <section className="card gp-inspector" aria-label="Grace Period Settings">
        <div className="gp-nav" role="tablist" aria-label="Grace period policies" aria-orientation="vertical">
          <div>
            <div className="gp-group-label">Muster Core</div>
            {coreItems.map((item) => {
              const isActive = selected.entry.key === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  className={isActive ? 'gp-item active' : 'gp-item'}
                  onClick={() => setFocusParam(item.key)}
                >
                  <span className="tool-cell">
                    <CoreGlyph />
                    <span>{item.label}</span>
                  </span>
                  <span className="tag">{formatGraceDuration(item.minutes)}</span>
                </button>
              )
            })}
          </div>

          {connectorItems.length > 0 && (
            <div>
              <div className="gp-group-label">Connectors</div>
              {connectorItems.map((item) => {
                const isActive = selected.entry.key === item.key
                return (
                  <button
                    key={item.key}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    className={isActive ? 'gp-item active' : 'gp-item'}
                    onClick={() => setFocusParam(item.key)}
                  >
                    <span className="tool-cell">
                      <ToolIcon tool={toolForApp(item.key)} size={16} />
                      <span>{item.label}</span>
                    </span>
                    <span className="tag">{formatGraceDuration(item.effective_minutes)}</span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <div className="gp-pane" role="tabpanel" aria-label={selected.entry.label}>
          <div>
            <div className="gp-pane-head">
              <span className="gp-tile">
                {isCore ? <CoreGlyph /> : <ToolIcon tool={toolForApp(selected.entry.key)} size={18} />}
              </span>
              <div>
                <h2 className="gp-pane-title">{selected.entry.label}</h2>
                <div className="list-sub">
                  {isCore ? 'Muster Core lifecycle policy' : 'Connector propagation policy'}
                </div>
              </div>
            </div>
            <p className="gp-pane-desc">{policyDescription}</p>
          </div>

          <div className="gp-policy-card">
            <div className="gp-section-label">Grace period</div>

            {editorSlot ? (
              editorSlot({
                data,
                selectedKey: selected.entry.key,
                canWrite,
                onNotify,
                onSaved: handleSaved,
              })
            ) : (
              <div className="gp-readonly-row">
                <span className="gp-duration-val">{longDuration}</span>
              </div>
            )}

            <div className="gp-threshold-wrap">
              <div
                className="gp-threshold-track"
                role="img"
                aria-label={
                  effectiveMinutes > 0
                    ? `Pending for ${shortDuration}, then Failing`
                    : 'Failing immediately'
                }
              >
                {effectiveMinutes > 0 && (
                  <div className="gp-bar-pending" style={{ width: `${pendingPct}%` }} />
                )}
                <div
                  className={effectiveMinutes <= 0 ? 'gp-bar-fail gp-bar-fail-full' : 'gp-bar-fail'}
                />
              </div>
              <div className="gp-threshold-meta">
                <span className="gp-threshold-caption">
                  {effectiveMinutes > 0
                    ? `Pending for ${shortDuration}, then Failing`
                    : 'Failing immediately'}
                </span>
                <span className="gp-threshold-legend">
                  {effectiveMinutes > 0 && (
                    <span className="gp-legend-chip">
                      <span className="gp-dot gp-dot-warn" aria-hidden="true" />
                      <span>0–{shortDuration} Pending</span>
                    </span>
                  )}
                  <span className="gp-legend-chip">
                    <span className="gp-dot gp-dot-bad" aria-hidden="true" />
                    <span>
                      {effectiveMinutes > 0 ? `After ${shortDuration} Failing` : 'Immediate Failing'}
                    </span>
                  </span>
                </span>
              </div>
            </div>
          </div>

          <div>
            <div className="gp-section-label">
              Tests referencing this grace period ({selected.entry.tests.length})
            </div>
            <div className="card gp-tests-card">
              {selected.entry.tests.length === 0 ? (
                <div className="empty-inline muted">
                  No access tests currently reference this grace period.
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Test</th>
                        <th scope="col">Kind</th>
                        <th scope="col">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selected.entry.tests.map((tst) => {
                        const targetId = testTargetId(tst)
                        const href = buildPath(null, 'findings', targetId)
                        return (
                          <tr
                            key={tst.id}
                            className="clickable-row"
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest('a, button')) return
                              onOpenTest?.(targetId)
                            }}
                          >
                            <td>
                              {onOpenTest ? (
                                <a
                                  href={href}
                                  className="link-btn row-title"
                                  onClick={inApp(() => onOpenTest(targetId))}
                                >
                                  {tst.title}
                                </a>
                              ) : (
                                <span className="row-title">{tst.title}</span>
                              )}
                            </td>
                            <td>
                              <span className="tag">Access</span>
                            </td>
                            <td>
                              <TestStatusPill status={tst.status as UnifiedTestRow['status']} />
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}
