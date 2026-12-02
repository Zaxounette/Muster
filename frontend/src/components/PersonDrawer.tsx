import { idpName, theIdp } from '../idp'
import { useEffect, useState } from 'react'
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from '@ui-sdk/react/drawer'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { StatusPill, type StatusTone } from './StatusPill'
import { formatDate, formatDateTime, formatRelative } from '../format'
import { accountTool, accountToolName, toolForApp } from '../tools'
import type { PersonAccess, PersonDetail, PersonEntry, PersonTool, ResidualItem } from '../types'
import { ToolIcon } from './ToolIcon'
import { appLabel as appName, label } from '../labels'

const FLAG_LABEL: Record<string, string> = {
  get not_in_idp() {
    return `Not in ${theIdp()}`
  },
  active_after_exit: 'Active after the exit',
  blocked_in_app: 'Blocked in an app',
}

/** M8 (P5): one word for where an expected access stands (a leaver's access is to be removed). */
function accessState(row: PersonAccess): { text: string; tone: 'ok' | 'warn' | 'bad' | 'neutral' } {
  // A leaver's access, and a mover's old access, must go.
  const leaver = row.lifecycle === 'leaver' || row.lifecycle === 'mover'
  if (row.result === 'conformant') return { text: leaver ? 'Removed' : 'Arrived', tone: 'ok' }
  if (row.result === 'unverifiable') return { text: 'Not provable', tone: 'neutral' }
  const what = leaver ? 'Not removed' : 'Missing'
  if (row.phase === 'stuck') return { text: `${what} · past the SLA`, tone: 'bad' }
  if (!row.phase) return { text: what, tone: 'warn' }
  return { text: `${what} · inside the SLA`, tone: 'warn' }
}

function tookText(row: PersonAccess): string {
  if (row.took) return row.took
  if (row.arrived_before_history) return 'There at the first check'
  if (row.result === 'conformant' && !row.arrived_at) return 'No history yet'
  return '—'
}

/** M8 (P5): "Active", "Moved on 3 Nov 2026", "Left on 3 Nov 2026". */
function lifecycleLine(lifecycle: PersonEntry['lifecycle'], since: string | null): string | null {
  if (lifecycle === 'mover') return since ? `Moved on ${formatDate(since)}` : 'Moved'
  if (lifecycle === 'leaver') return since ? `Left on ${formatDate(since)}` : 'Left'
  return null
}

function toolKey(tool: PersonTool): string {
  return `${tool.source}:${tool.app}:${tool.external_id}`
}

function ToolCell({ tool }: { tool: PersonTool }) {
  return (
    <span className="pane-tool">
      <ToolIcon tool={accountTool(tool.app, tool.source)} size={14} />
      {accountToolName(tool.app, tool.source)}
    </span>
  )
}

// Connector attributes such as "Last sign-in" arrive as ISO times.
const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/

/**
 * "jobLevel" -> "Job level", "worker_type" -> "Worker type"; a name that
 * already reads as words ("Time zone") stays (design critique, Later 15).
 */
function attributeLabel(name: string): string {
  if (/\s/.test(name)) return name
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim().toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const RESIDUAL: Record<ResidualItem['status'], { label: string; tone: string }> = {
  drift: { label: 'Works now', tone: 'bad' },
  warn: { label: 'Revoke needed', tone: 'warn' },
  unk: { label: 'Not read', tone: 'unk' },
  ok: { label: 'None', tone: 'ok' },
}

function Residual({ items, onOpenGrant }: { items: ResidualItem[]; onOpenGrant?: (id: string) => void }) {
  if (items.length === 0) return null
  return (
    <section className="pane-section">
      <div className="residual">
        <span className="residual-title">After the exit</span>
        <ul>
          {items.map((item) => {
            const tone = RESIDUAL[item.status]
            return (
              <li key={`${item.grant_id}-${item.name}`}>
                <button
                  type="button"
                  className="residual-row"
                  onClick={() => onOpenGrant?.(item.grant_id)}
                  disabled={!onOpenGrant}
                >
                  <ToolIcon tool={toolForApp(item.app)} size={14} />
                  <span className="residual-text">
                    <span>
                      {appName(item.app)} · {item.name}: {item.detail}
                    </span>
                    {item.note && item.status !== 'ok' && <span className="list-sub">{item.note}</span>}
                  </span>
                  <StatusPill tone={tone.tone as StatusTone} label={tone.label} />
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </section>
  )
}

interface PersonDrawerProps {
  /** The directory row that the viewer selected. */
  person: PersonEntry | null
  onClose: () => void
  onOpenFindings: (person: PersonEntry) => void
  /** M8 (P5): open the issue of an access or a risk. */
  onOpenIssue?: (id: string) => void
  /** #61: open GrantDrawer for an expected access or post-exit residual item. */
  onOpenGrant?: (grantId: string) => void
}

/**
 * The person pane: each attribute and each group or team that a connector
 * read for this person, for all tools or for one tool.
 */
export function PersonDrawer({ person, onClose, onOpenFindings, onOpenIssue, onOpenGrant }: PersonDrawerProps) {
  const [data, setData] = useState<PersonDetail | null>(null)
  const [residual, setResidual] = useState<ResidualItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [filter, setFilter] = useState('all')

  useEffect(() => {
    if (!person) return
    // The parent remounts this pane for each person, so state starts empty.
    let cancelled = false
    api
      .personDetail(person.key)
      .then((body) => {
        if (!cancelled) {
          setData(body)
          setError(null)
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    if (person.lifecycle === 'leaver' || person.product === 'leavers') {
      api
        .leavers()
        .then((body) => {
          if (cancelled) return
          const match = body.leavers.find(
            (item) =>
              (person.person_id && item.person.id === person.person_id) ||
              (person.email && item.person.email.toLowerCase() === person.email.toLowerCase()),
          )
          setResidual(match?.residual ?? [])
        })
        .catch(() => {
          if (!cancelled) setResidual([])
        })
    }
    return () => {
      cancelled = true
    }
  }, [person, reload])

  // ui-sdk beta: Escape does not fire for a controlled, triggerless drawer.
  useEffect(() => {
    if (!person) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [person, onClose])

  const tools = data?.tools ?? []
  const shown = filter === 'all' ? tools : tools.filter((t) => toolKey(t) === filter)
  const many = shown.length > 1
  const attributeCount = shown.reduce((n, tool) => n + tool.attributes.length, 0)
  const groups = shown.flatMap((tool) =>
    tool.groups === null ? [{ tool, name: null as string | null }] : tool.groups.map((name) => ({ tool, name })),
  )
  const findings = person?.findings.open ?? 0

  return (
    <Drawer
      open={person !== null}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      side="right"
    >
      <DrawerBackdrop className="drawer-backdrop" onClick={onClose} />
      <DrawerContent className="drawer">
        <div className="drawer-head">
          <div>
            <DrawerTitle className="drawer-title">{person?.name ?? 'Person'}</DrawerTitle>
            <DrawerDescription className="list-sub">{person?.email || 'no email'}</DrawerDescription>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close">
            ×
          </DrawerClose>
        </div>

        <div className="drawer-body">
          {person && (
            <div className="pane-summary">
              <span className="pane-tags">
                <span className="tag">
                  {idpName() || 'Identity provider'}: {person.idp_status ? label('account', person.idp_status) : `not in ${theIdp()}`}
                </span>
                {lifecycleLine(person.lifecycle, data?.lifecycle_since ?? null) && (
                  <span className="tag">{lifecycleLine(person.lifecycle, data?.lifecycle_since ?? null)}</span>
                )}
                {person.flags.map((flag) => (
                  <span key={flag} className="tag warn-tag">
                    {FLAG_LABEL[flag] ?? flag}
                  </span>
                ))}
              </span>
              <button type="button" className="btn primary small" onClick={() => onOpenFindings(person)}>
                {findings > 0 ? `Open issues (${findings})` : 'Open issues'}
              </button>
            </div>
          )}

          {error && <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />}
          {!data && !error && <div className="panel-state">Loading attributes…</div>}

          {data && (
            <>
              <section className="pane-section">
                <h3>Access · {data.access.length}</h3>
                {data.access.length === 0 ? (
                  <p className="list-sub">No baseline gives this person access.</p>
                ) : (
                  <div className="table-wrap">
                    <table className="pane-table person-access">
                      <thead>
                        <tr>
                          <th>Tool</th>
                          <th>Group</th>
                          <th>Result</th>
                          <th>Time taken</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.access.map((row) => {
                          const state = accessState(row)
                          const chip = <StatusPill tone={state.tone as StatusTone} label={state.text} />
                          return (
                            <tr key={row.grant_id}>
                              <td>
                                <span className="pane-tool">
                                  <ToolIcon tool={accountTool(row.app, '')} size={14} />
                                  {accountToolName(row.app, '')}
                                </span>
                              </td>
                              <td className="mono">
                                {onOpenGrant ? (
                                  <button type="button" className="link-btn mono" onClick={() => onOpenGrant(row.grant_id)}>
                                    {row.group}
                                  </button>
                                ) : (
                                  row.group
                                )}
                                {row.lifecycle === 'mover' && <span className="list-sub"> (old access)</span>}
                              </td>
                              <td>
                                {row.issue_id && onOpenIssue ? (
                                  <button type="button" className="link-btn" onClick={() => onOpenIssue(row.issue_id as string)}>
                                    {chip}
                                  </button>
                                ) : (
                                  chip
                                )}
                              </td>
                              <td className="list-sub">{tookText(row)}</td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {residual.length > 0 && <Residual items={residual} onOpenGrant={onOpenGrant} />}

              {data.risks.length > 0 && (
                <section className="pane-section">
                  <h3>Risks · {data.risks.length}</h3>
                  <ul className="pane-accounts pane-risks">
                    {data.risks.map((risk) => (
                      <li key={risk.finding_id}>
                        <span className="pane-tool">
                          <ToolIcon tool={accountTool(risk.app, '')} size={14} />
                          {accountToolName(risk.app, '')}
                        </span>
                        <span>{risk.step || risk.label}</span>
                        <span className="list-sub">since {formatRelative(risk.first_seen)}</span>
                        {risk.issue_id && onOpenIssue && (
                          <button type="button" className="link-btn" onClick={() => onOpenIssue(risk.issue_id as string)}>
                            Open the issue
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              <details className="pane-more">
                <summary>Accounts, attributes and groups</summary>
              <SegmentedControl
                aria-label="Tool"
                className="seg pane-filter"
                value={filter}
                onValueChange={(next) => {
                  if (next) setFilter(next)
                }}
              >
                <SegmentedControlIndicator className="seg-indicator" />
                <SegmentedControlItem value="all" className="seg-item">
                  All
                </SegmentedControlItem>
                {tools.map((tool) => (
                  <SegmentedControlItem key={toolKey(tool)} value={toolKey(tool)} className="seg-item">
                    {accountToolName(tool.app, tool.source)}
                  </SegmentedControlItem>
                ))}
              </SegmentedControl>

              <section className="pane-section">
                <h3>Accounts</h3>
                {(() => {
                  const distinctIdps = new Set(tools.map((t) => t.source_idp).filter((v): v is string => Boolean(v)))
                  const showSourceIdp = distinctIdps.size > 1
                  return (
                    <ul className="pane-accounts">
                      {shown.map((tool) => (
                        <li key={toolKey(tool)}>
                          <ToolCell tool={tool} />
                          <StatusPill tone={tool.status === 'active' ? 'ok' : 'neutral'} label={label('account', tool.status)} />
                          {showSourceIdp && tool.source_idp && (
                            <span className="tag" title="Source identity provider">{tool.source_idp}</span>
                          )}
                          <span className="list-sub mono">{tool.external_id}</span>
                          <span className="list-sub">read {formatRelative(tool.last_seen)}</span>
                        </li>
                      ))}
                    </ul>
                  )
                })()}
              </section>

              <section className="pane-section">
                <h3>Attributes · {attributeCount}</h3>
                {attributeCount === 0 ? (
                  <p className="list-sub">The connector read no attributes.</p>
                ) : (
                  // One section for each tool (design critique, Later 15).
                  shown
                    .filter((tool) => tool.attributes.length > 0)
                    .map((tool) => (
                      <div key={toolKey(tool)} className="pane-tool-block">
                        {many && (
                          <h4 className="pane-tool-head">
                            <ToolCell tool={tool} />
                          </h4>
                        )}
                        <dl className="pane-attrs">
                          {tool.attributes.map((row, index) => (
                            <div key={`${row.name}-${index}`} className="pane-attr">
                              <dt>
                                {attributeLabel(row.name)}
                                {attributeLabel(row.name) !== row.name && <span className="mono-key">{row.name}</span>}
                              </dt>
                              <dd className="pane-value">{ISO_TIME.test(row.value) ? formatDateTime(row.value) : row.value}</dd>
                            </div>
                          ))}
                        </dl>
                      </div>
                    ))
                )}
              </section>

              <section className="pane-section">
                <h3>Groups and teams · {groups.filter((g) => g.name !== null).length}</h3>
                {groups.length === 0 ? (
                  <p className="list-sub">Not a member of any group or team.</p>
                ) : (
                  <div className="table-wrap">
                    <table className="pane-table">
                      <thead>
                        <tr>
                          {many && <th>Tool</th>}
                          <th>Group or team</th>
                        </tr>
                      </thead>
                      <tbody>
                        {groups.map((row, index) => (
                          <tr key={`${toolKey(row.tool)}-${row.name ?? 'none'}-${index}`}>
                            {many && (
                              <td>
                                <ToolCell tool={row.tool} />
                              </td>
                            )}
                            <td className={row.name === null ? 'list-sub' : 'mono'}>
                              {row.name ?? 'This integration cannot read groups for this app.'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
              </details>
            </>
          )}
        </div>
      </DrawerContent>
    </Drawer>
  )
}
