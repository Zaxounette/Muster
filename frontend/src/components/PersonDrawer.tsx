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
import { TestStatusPill } from './StatusChip'
import { formatDate, formatDateTime, formatRelative } from '../format'
import { accountTool, accountToolName, toolForApp } from '../tools'
import type { PersonAccess, PersonDetail, PersonEntry, PersonProfile, PersonTool, ResidualItem } from '../types'
import { ToolIcon } from './ToolIcon'
import { appLabel as appName, label } from '../labels'

const FLAG_LABEL: Record<string, string> = {
  get not_in_idp() {
    return `Not in ${theIdp()}`
  },
  active_after_exit: 'Active after the exit',
  blocked_in_app: 'Blocked in an app',
}

function accessResourceName(row: PersonAccess): string {
  if (row.group === 'account') {
    return `${accountToolName(row.app, '')} account`
  }
  return row.group
}

function lifecycleLine(lifecycle: PersonEntry['lifecycle'], since: string | null): string | null {
  if (lifecycle === 'leaver') return since ? `Left on ${formatDate(since)}` : 'Left'
  return null
}

function isSharedOrUnmanaged(person: PersonEntry): boolean {
  if (person.flags.includes('not_in_idp') || person.idp_status === null) return true
  const lower = `${person.name} ${person.email}`.toLowerCase()
  return lower.includes('shared') || lower.includes('mailbox') || lower.includes('service')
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
 * already reads as words ("Time zone") stays.
 */
function attributeLabel(name: string): string {
  if (/\s/.test(name)) return name
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim().toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const PROFILE_ATTR_ORDER = [
  'department',
  'title',
  'manager',
  'workerType',
  'location',
  'hireDate',
  'ou',
  'twoStepEnrolled',
  'license',
  'lastLogin',
  'timeZone',
] as const

const PROFILE_ATTR_LABELS: Record<string, string> = {
  department: 'Department',
  title: 'Title',
  manager: 'Manager',
  workerType: 'Worker type',
  location: 'Location',
  hireDate: 'Hire date',
  ou: 'Org unit',
  twoStepEnrolled: '2SV enrolled',
  license: 'License',
  lastLogin: 'Last sign-in',
}

function profileAttrLabel(key: string): string {
  if (PROFILE_ATTR_LABELS[key]) return PROFILE_ATTR_LABELS[key]
  const colon = key.indexOf(':')
  if (colon > 0) {
    const app = key.slice(0, colon)
    const attr = key.slice(colon + 1)
    return `${appName(app)} · ${attributeLabel(attr)}`
  }
  return attributeLabel(key)
}

function DirectoryProfile({ profile }: { profile: PersonProfile }) {
  const attrKeys = Object.keys(profile.attributes)
    .filter((k) => Boolean(PROFILE_ATTR_LABELS[k]) || k.includes(':'))
    .sort((a, b) => {
    const ia = PROFILE_ATTR_ORDER.indexOf(a as (typeof PROFILE_ATTR_ORDER)[number])
    const ib = PROFILE_ATTR_ORDER.indexOf(b as (typeof PROFILE_ATTR_ORDER)[number])
    if (ia !== -1 && ib !== -1) return ia - ib
    if (ia !== -1) return -1
    if (ib !== -1) return 1
    return a.localeCompare(b)
  })
  const hasContent =
    attrKeys.length > 0 || profile.standing_privileges.length > 0 || profile.linked_apps.length > 0
  if (!hasContent) return null

  return (
    <section className="pane-section">
      <h3>Directory profile</h3>
      <div className="pane-tool-block">
        {profile.standing_privileges.length > 0 && (
          <div className="pane-tags" aria-label="Standing privileges">
            {profile.standing_privileges.map((priv) => (
              <span key={`${priv.app}:${priv.privilege}`} className="tag warn-tag">
                <span className="pane-tool">
                  <ToolIcon tool={toolForApp(priv.app)} size={12} />
                  {priv.privilege} · {priv.app_label}
                </span>
              </span>
            ))}
          </div>
        )}

        {attrKeys.length > 0 && (
          <dl className="pane-attrs">
            {attrKeys.map((key) => {
              const value = profile.attributes[key]
              return (
                <div key={key} className="pane-attr">
                  <dt>{profileAttrLabel(key)}</dt>
                  <dd className="pane-value">{ISO_TIME.test(value) ? formatDateTime(value) : value}</dd>
                </div>
              )
            })}
          </dl>
        )}

        {profile.linked_apps.length > 0 && (
          <ul className="pane-accounts" aria-label="Linked accounts">
            {profile.linked_apps.map((app) => (
              <li key={`${app.app}:${app.external_id}`}>
                <span className="pane-tool">
                  <ToolIcon tool={accountTool(app.app, '')} size={14} />
                  {app.app_label}
                </span>
                <StatusPill
                  tone={app.status === 'active' ? 'ok' : 'neutral'}
                  label={label('account', app.status)}
                />
                {app.privilege && <span className="tag warn-tag">{app.privilege}</span>}
                {app.group_count !== null && app.group_count > 0 && (
                  <span className="list-sub">
                    {app.group_count} {app.group_count === 1 ? 'group' : 'groups'}
                  </span>
                )}
                {app.observed_at && (
                  <span className="list-sub">observed {formatRelative(app.observed_at)}</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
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
  onOpenFindings?: (person: PersonEntry) => void
  /** Open the issue of an access or a risk. */
  onOpenIssue?: (id: string) => void
  /** Open GrantDrawer for an expected access or post-exit residual item. */
  onOpenGrant?: (grantId: string) => void
}

/**
 * The person pane: each attribute and each group or team that a connector
 * read for this person, for all tools or for one tool.
 */
export function PersonDrawer({ person, onClose, onOpenIssue, onOpenGrant }: PersonDrawerProps) {
  const [data, setData] = useState<PersonDetail | null>(null)
  const [residual, setResidual] = useState<ResidualItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [filter, setFilter] = useState('all')

  useEffect(() => {
    if (!person) return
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

  // Reconcile residual OAuth status with active OAuth risks so the drawer never contradicts itself.
  const reconciledResidual = residual.map((item) => {
    if (item.status !== 'ok' || !item.name.toLowerCase().includes('oauth')) return item
    const oauthRisks = (data?.risks ?? []).filter(
      (r) =>
        r.app === item.app &&
        (`${r.label} ${r.step}`.toLowerCase().includes('oauth')),
    )
    if (oauthRisks.length === 0) return item
    return {
      ...item,
      status: 'warn' as const,
      detail: `${oauthRisks.length} ${oauthRisks.length === 1 ? 'active OAuth token remains' : 'active OAuth tokens remain'}`,
      note: 'Revoke active OAuth token grants in the app admin console.',
    }
  })

  const nonPerson = person ? isSharedOrUnmanaged(person) : false
  const visibleFlags = (person?.flags ?? []).filter(
    (flag) => !(flag === 'not_in_idp' && !person?.idp_status),
  )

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
            <DrawerTitle className="drawer-title">{person?.name ?? 'User'}</DrawerTitle>
            <DrawerDescription className="list-sub">{person?.email || 'no email'}</DrawerDescription>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close" onClick={onClose}>
            ×
          </DrawerClose>
        </div>

        <div className="drawer-body">
          {person && (
            <div className="pane-summary">
              <span className="pane-tags">
                {person.idp_status ? (
                  <span className="tag">
                    {idpName() || 'Identity provider'}: {label('account', person.idp_status)}
                  </span>
                ) : (
                  <span className="tag warn-tag">{FLAG_LABEL.not_in_idp}</span>
                )}
                {lifecycleLine(person.lifecycle, data?.lifecycle_since ?? null) && (
                  <span className="tag">{lifecycleLine(person.lifecycle, data?.lifecycle_since ?? null)}</span>
                )}
                {visibleFlags.map((flag) => (
                  <span key={flag} className="tag warn-tag">
                    {FLAG_LABEL[flag] ?? flag}
                  </span>
                ))}
              </span>
            </div>
          )}

          {error && <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />}
          {!data && !error && <div className="panel-state">Loading attributes…</div>}

          {data && (
            <>
              {data.profile && <DirectoryProfile profile={data.profile} />}

              <section className="pane-section">
                <h3>Access · {data.access.length}</h3>
                {data.access.length === 0 ? (
                  <p className="list-sub">
                    {nonPerson
                      ? 'No baseline gives this account access.'
                      : 'No baseline gives this person access.'}
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table className="pane-table person-access">
                      <thead>
                        <tr>
                          <th>Resource</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.access.map((row) => {
                          const resourceLabel = accessResourceName(row)
                          const pill = (
                            <TestStatusPill
                              result={row.result}
                              phase={row.phase}
                              overdueMinutes={row.overdue_minutes}
                            />
                          )
                          return (
                            <tr key={row.grant_id}>
                              <td>
                                <div className="person-access-resource">
                                  <ToolIcon tool={accountTool(row.app, '')} size={16} />
                                  <div className="person-access-resource-text">
                                    {onOpenGrant ? (
                                      <button
                                        type="button"
                                        className="link-btn mono-sm"
                                        onClick={() => onOpenGrant(row.grant_id)}
                                      >
                                        {resourceLabel}
                                      </button>
                                    ) : (
                                      <span className="mono-sm">{resourceLabel}</span>
                                    )}
                                    <span className="list-sub">{accountToolName(row.app, '')}</span>
                                  </div>
                                </div>
                              </td>
                              <td>
                                {row.issue_id && onOpenIssue ? (
                                  <button
                                    type="button"
                                    className="link-btn"
                                    onClick={() => onOpenIssue(row.issue_id as string)}
                                  >
                                    {pill}
                                  </button>
                                ) : (
                                  pill
                                )}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {reconciledResidual.length > 0 && <Residual items={reconciledResidual} onOpenGrant={onOpenGrant} />}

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
                            Open test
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
                                <dt>{attributeLabel(row.name)}</dt>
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
