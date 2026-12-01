import { subjectHref, subjectKey } from '../subject'
import { safeHttpUrl } from '../url'
import { useEffect, useState } from 'react'
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@ui-sdk/react/menu'
import { ApiError, api, errorMessage } from '../api'
import { formatAge, formatDateTime } from '../format'
import { label, plural } from '../labels'
import { buildPath, inApp } from '../router'
import { toolForApp } from '../tools'
import type { ActionKind, FindingGroup, FindingGroupMember, Product } from '../types'
import { ActionDialog } from './ActionDialog'
import { AddToBaselineDialog } from './AddToBaselineDialog'
import { RawResponse } from './RawResponse'
import { DONE, appName, groupActions, groupTitle, isFindingType } from '../rootCause'
import { StatusChip, TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'
import { LinkDialog } from './LinkDialog'

// The root cause page (design critique, Next 10, board 5): what happened in
// one paragraph, a numbered fix, the people, details and activity.

type DialogKind = Exclude<ActionKind, 'reopen'>

interface RootCausePageProps {
  groupId: string
  product: Product
  version: number
  canWrite: boolean
  canEditSpec: boolean
  me: string
  onBack: () => void
  onOpenGrant: (grantId: string) => void
  onOpenRootCause: (id: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated: () => void
  /** Open a finding type's page (Settings > Finding types). */
  onOpenFindingType?: (typeId: string) => void
}

/** Columns that differ between people; the rest is one shared line. */
const COLUMNS: { key: string; title: string; value: (m: FindingGroupMember) => string }[] = [
  { key: 'step', title: 'Failed step', value: (m) => m.hop.name },
  { key: 'status', title: 'Status', value: (m) => label('status', m.status) },
]

export function RootCausePage({
  groupId,
  product,
  version,
  canWrite,
  canEditSpec,
  me: _me,
  onBack,
  onOpenGrant,
  onOpenRootCause: _onOpenRootCause,
  onNotify,
  onMutated,
  onOpenFindingType,
}: RootCausePageProps) {
  const [group, setGroup] = useState<FindingGroup | null>(null)
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null)
  const [reload, setReload] = useState(0)
  const [retesting, setRetesting] = useState(false)
  const [section, setSection] = useState<'results' | 'evidence' | 'history'>('results')
  const [resultFilter, setResultFilter] = useState<'all' | 'passing' | 'failing'>('all')
  const [memberQuery, setMemberQuery] = useState('')
  const [memberLimit, setMemberLimit] = useState(50)
  const [evidenceMode, setEvidenceMode] = useState<'plain' | 'logic'>('plain')
  const [dialog, setDialog] = useState<DialogKind | null>(null)
  const [addToBaseline, setAddToBaseline] = useState(false)
  const [linking, setLinking] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .findingGroup(groupId)
      .then((body) => {
        if (cancelled) return
        setGroup(body)
        setMemberQuery('')
        setMemberLimit(50)
        setError(null)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        const text = errorMessage(err)
        setError({ text, missing: err instanceof ApiError && err.status === 404 })
      })
    return () => {
      cancelled = true
    }
  }, [groupId, version, reload])

  const listHref = buildPath(product, product === 'leavers' ? 'leaver-findings' : 'findings')
  const crumb = (
    <nav className="rcp-crumb" aria-label="Breadcrumb">
      <a href={listHref} onClick={inApp(onBack)}>
        Tests
      </a>
      <span aria-hidden="true">/</span>
      <span aria-current="page">{group ? groupTitle(group) : 'Test'}</span>
    </nav>
  )

  if (error) {
    return (
      <div className="rcp">
        {crumb}
        <div className={error.missing ? 'empty' : 'error-box'}>
          <span>
            {error.missing
              ? 'This issue is closed, or it does not exist. An issue closes when the access arrives.'
              : error.text}
          </span>
          {!error.missing && (
            <button type="button" className="btn small" onClick={() => setReload((n) => n + 1)}>
              Try again
            </button>
          )}
        </div>
      </div>
    )
  }
  if (!group) {
    return (
      <div className="rcp">
        {crumb}
        <div className="panel-state">Loading issue…</div>
      </div>
    )
  }

  const perform = async (kind: ActionKind, values?: { assignee?: string; note?: string; minutes?: number }) => {
    try {
      await api.groupAction(group.id, kind, values)
      onNotify('ok', `${DONE[kind]}: ${groupTitle(group)}`)
      setDialog(null)
      setReload((n) => n + 1)
      onMutated()
    } catch (err) {
      onNotify('error', errorMessage(err))
      throw err
    }
  }

  const actions = groupActions(group)
  const more: { key: string; text: string; run: () => void }[] = []
  if (canWrite) {
    if (actions.includes('mute')) more.push({ key: 'mute', text: 'Mute', run: () => setDialog('mute') })
    if (canEditSpec && group.kind === 'stale_access' && group.members.length > 0)
      more.push({ key: 'baseline', text: 'Add to baseline', run: () => setAddToBaseline(true) })
    if (actions.includes('reopen'))
      more.push({ key: 'reopen', text: 'Reopen', run: () => void perform('reopen').catch(() => undefined) })
  }

  const isNonUserMember = (m: FindingGroupMember) =>
    m.person.id.startsWith('config:') || m.person.id.startsWith('connector:')
  const affectedMembers = group.members.filter((m) => !isNonUserMember(m))
  const needle = memberQuery.trim().toLowerCase()
  const filteredMembers = needle
    ? affectedMembers.filter((m) =>
        [m.person.name, m.person.email ?? '', m.detail ?? '', m.hop.name].some((s) => s.toLowerCase().includes(needle)),
      )
    : affectedMembers
  const visibleMembers = filteredMembers.slice(0, memberLimit)
  const scopeItems = group.members
    .filter(isNonUserMember)
    .map((m) => m.detail || m.person.name)
    .filter(Boolean)

  const varying = COLUMNS.filter((col) => new Set(affectedMembers.map(col.value)).size > 1)
  const shared =
    affectedMembers.length > 0
      ? COLUMNS.filter((col) => !varying.includes(col)).map((col) => col.value(affectedMembers[0]))
      : []
  const remedy = group.remedy
  const ageText =
    group.phase === 'stuck' || group.phase === 'transient' ? ` · ${formatAge(group.oldest_age_minutes)}` : ''
  const owner = group.assignees.length ? group.assignees.join(', ') : null

  return (
    <div className="rcp">
      {crumb}

      <header className="rcp-head">
        <div className="rcp-head-main">
          <h1 className="rcp-title">
            <ToolIcon tool={toolForApp(group.app)} size={28} />
            <span>{groupTitle(group)}</span>
          </h1>
          <div className="rcp-meta">
          <TestStatusPill phase={group.phase} status={group.status} />
          <span className={`pill ${group.phase === 'stuck' ? 'bad' : group.phase === 'transient' ? 'warn' : 'neutral'}`}>
            <span className="pill-dot" aria-hidden="true" />
            {label('phase', group.phase)}
            {ageText}
          </span>
          <StatusChip kind="status" value={group.status} />
          <span className="muted">
            {appName(group.app)} · {group.baseline_id === 'no-baseline' ? 'no baseline' : `baseline ${group.baseline_id}`} ·{' '}
            {group.kind === 'connector_stale'
              ? 'no successful read'
              : affectedMembers.length === 0
                ? `0 users affected${scopeItems.length > 0 ? ` · Scope: ${scopeItems.join(', ')}` : group.group ? ` · Scope: ${group.group}` : ''}`
                : isFindingType(group)
                  ? `${affectedMembers.length} affected`
                  : `${group.blast_radius.affected} of ${plural(group.blast_radius.expected, 'user')}`}
          </span>
          </div>
        </div>
        <div className="rcp-actions">
          <button
            type="button"
            className="btn"
            disabled={retesting}
            onClick={() => {
              setRetesting(true)
              void api
                .reconcile('full')
                .then(() => {
                  onNotify('ok', 'Retest complete.')
                  setReload((n) => n + 1)
                  onMutated()
                })
                .catch((err: unknown) => onNotify('error', errorMessage(err)))
                .finally(() => setRetesting(false))
            }}
          >
            {retesting ? 'Retesting…' : 'Retest now'}
          </button>
          {safeHttpUrl(remedy?.console_url) && (
            <a className="btn primary" href={safeHttpUrl(remedy?.console_url)!} target="_blank" rel="noreferrer noopener">
              {remedy?.console_label ?? 'Open the admin console'} ↗
            </a>
          )}
          {canWrite && actions.includes('acknowledge') && (
            <button type="button" className="btn" onClick={() => setDialog('acknowledge')}>
              Acknowledge
            </button>
          )}
          {more.length > 0 && (
            <Menu>
              <MenuTrigger className="btn">More</MenuTrigger>
              <MenuContent className="menu-popup" align="start">
                {more.map((item) => (
                  <MenuItem key={item.key} className="menu-item" onSelect={item.run}>
                    {item.text}
                  </MenuItem>
                ))}
              </MenuContent>
            </Menu>
          )}
        </div>
      </header>

      <nav className="tabbar" aria-label="Test sections">
        <button type="button" className={`tabbar-item${section === 'results' ? ' on' : ''}`} onClick={() => setSection('results')}>
          Results <span className="tabbar-c">{affectedMembers.length}</span>
        </button>
        <button type="button" className={`tabbar-item${section === 'evidence' ? ' on' : ''}`} onClick={() => setSection('evidence')}>
          Evidence
        </button>
        <button type="button" className={`tabbar-item${section === 'history' ? ' on' : ''}`} onClick={() => setSection('history')}>
          History
        </button>
      </nav>

      <div className="rcp-grid">
        <div className="rcp-main">
          {section === 'results' && (
            <>
              <section className="card rcp-card rcp-issue" aria-labelledby="rcp-what">
            <h2 className="rcp-label" id="rcp-what">
              What happened
            </h2>
            <p className="rcp-summary">{(group.what_happened ?? [group.summary]).join(' ')}</p>

            {(group.fix ?? []).length > 0 && (
              <div className="rcp-fix">
                <h3>Fix</h3>
                <ol>
                  {(group.fix ?? []).map((step) => (
                    <li key={step}>{step}</li>
                  ))}
                </ol>
              </div>
            )}

            <p className="rcp-more">
              {group.finding_type && (
                <a
                  href={buildPath('baseline', 'finding-types', null, null, group.finding_type.id)}
                  onClick={inApp(() => onOpenFindingType?.(group.finding_type!.id))}
                >
                  About this test
                </a>
              )}
            </p>

            {(group.root.detail || group.root.note || group.root.evidence || group.likely_cause) && (
              <details className="rcp-evidence-box">
                <summary>Show the evidence</summary>
                {(group.root.detail || group.root.note) && (
                  <p className="rcp-evidence">
                    {group.root.name}
                    {group.root.detail ? `: ${group.root.detail}` : ''}
                    {group.root.note ? `. ${group.root.note}` : ''}
                  </p>
                )}
                {group.root.evidence && <p className="rcp-evidence">Evidence: {group.root.evidence}</p>}
                {group.likely_cause && (
                  <p className="rcp-evidence">
                    Likely cause: {group.likely_cause.summary || group.likely_cause.action} · by{' '}
                    {group.likely_cause.actor || 'an unknown actor'} · {formatDateTime(group.likely_cause.occurred_at)}
                    {group.likely_cause.synthetic ? ' · demo data' : ''}. This is a correlation by time and target,
                    not proof.
                  </p>
                )}
                {group.likely_cause?.raw && <RawResponse raw={group.likely_cause.raw} label="Show the event" />}
              </details>
            )}

            {group.vendor_incident && (
              <p className="incident-flag">
                Vendor incident: {group.vendor_incident.title}. This is context only. It does not change the
                findings.
              </p>
            )}
          </section>

          <section className="card rcp-card rcp-people" aria-labelledby="rcp-people">
            <div className="rcp-people-head">
              <h2 id="rcp-people">
                {group.kind === 'unmanaged_account' ? 'Accounts' : 'Affected'} · {affectedMembers.length}
              </h2>
              {affectedMembers.length > 0 && (
                <div className="seg" role="group" aria-label="Result filter">
                  <button type="button" className={`seg-item${resultFilter === 'all' ? ' on' : ''}`} onClick={() => setResultFilter('all')}>
                    All · {group.blast_radius.expected || affectedMembers.length}
                  </button>
                  <button type="button" className={`seg-item${resultFilter === 'passing' ? ' on' : ''}`} onClick={() => setResultFilter('passing')}>
                    Passing · {Math.max(0, (group.blast_radius.expected || affectedMembers.length) - group.blast_radius.affected)}
                  </button>
                  <button type="button" className={`seg-item${resultFilter === 'failing' ? ' on' : ''}`} onClick={() => setResultFilter('failing')}>
                    Failing · {affectedMembers.length}
                  </button>
                </div>
              )}
              {shared.length > 0 && <span className="muted">All: {shared.join(' · ')}</span>}
              {affectedMembers.length > 0 && (
                <input
                  type="search"
                  className="input"
                  placeholder="Filter affected users…"
                  aria-label="Filter affected users"
                  value={memberQuery}
                  onChange={(e) => {
                    setMemberQuery(e.target.value)
                    setMemberLimit(50)
                  }}
                />
              )}
            </div>
            {affectedMembers.length === 0 ? (
              <div className="empty-inline muted">No users affected yet</div>
            ) : resultFilter === 'passing' ? (
              <div className="empty-inline muted">
                Passing users are not listed in this issue. {Math.max(0, (group.blast_radius.expected || affectedMembers.length) - group.blast_radius.affected)} users pass this test.
              </div>
            ) : filteredMembers.length === 0 ? (
              <div className="empty-inline muted">No matching users.</div>
            ) : (
            <>
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">{group.kind === 'unmanaged_account' ? 'Account' : 'User'}</th>
                  {varying.map((col) => (
                    <th scope="col" key={col.key}>
                      {col.title}
                    </th>
                  ))}
                  <th scope="col">Age</th>
                </tr>
              </thead>
              <tbody>
                {visibleMembers.map((member) => (
                  <tr key={member.finding_id}>
                    <td>
                      <a
                        className="rcp-person"
                        href={subjectHref(subjectKey(member))}
                        onClick={inApp(() => onOpenGrant(subjectKey(member)))}
                      >
                        <strong>{member.person.name}</strong>
                        {member.person.email && <span className="muted">{member.person.email}</span>}
                        {member.detail && <span className="muted">{member.detail}</span>}
                      </a>
                    </td>
                    {varying.map((col) => (
                      <td key={col.key}>{col.value(member)}</td>
                    ))}
                    <td className="muted">{formatAge(member.age_minutes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {filteredMembers.length > memberLimit && (
              <div className="rcp-more">
                <button type="button" className="btn" onClick={() => setMemberLimit((n) => n + 50)}>
                  Show more ({filteredMembers.length - memberLimit} remaining)
                </button>
              </div>
            )}
            </>
            )}
          </section>
            </>
          )}

          {section === 'evidence' && (
            <section className="card rcp-card" aria-labelledby="rcp-ev-head">
              <div className="rcp-people-head">
                <h2 id="rcp-ev-head">What this test covers</h2>
                <div className="seg" role="group" aria-label="View">
                  <button type="button" className={`seg-item${evidenceMode === 'plain' ? ' on' : ''}`} onClick={() => setEvidenceMode('plain')}>
                    Plain text
                  </button>
                  <button type="button" className={`seg-item${evidenceMode === 'logic' ? ' on' : ''}`} onClick={() => setEvidenceMode('logic')}>
                    Logic
                  </button>
                </div>
              </div>
              {evidenceMode === 'plain' ? (
                <div style={{ padding: '12px 0' }}>
                  <p className="rcp-summary">{(group.what_happened ?? [group.summary]).join(' ')}</p>
                  {group.root.detail && <p className="rcp-evidence">{group.root.name}: {group.root.detail}</p>}
                  {group.root.evidence && <p className="rcp-evidence">Evidence: {group.root.evidence}</p>}
                </div>
              ) : (
                <pre className="logic-code">{`test: ${group.id}\napplication: ${group.app}\nbaseline: ${group.baseline_id}\nsla: ${group.sla_minutes ?? 60}m\n\nfor each user matching baseline ${group.baseline_id}\n  result(user, baseline, ${group.group}):\n    passing  if user is in ${group.app} group ${group.group}\n    failing  if not passing`}</pre>
              )}
            </section>
          )}

          {section === 'history' && (() => {
            const missedDays = group.phase === 'stuck' ? Math.max(1, Math.min(30, Math.ceil((group.oldest_age_minutes || 60) / 1440))) : 0
            const days = Array.from({ length: 30 }, (_, i) => i >= 30 - missedDays)
            return (
              <section className="card rcp-card" aria-labelledby="rcp-hist-head">
                <div className="rcp-people-head">
                  <div>
                    <h2 id="rcp-hist-head">SLA compliance (last 30 days)</h2>
                    <p className="card-sub">
                      Red only for past-SLA failures (SLA missed). Green for passing or resolved inside the SLA.
                    </p>
                  </div>
                  <div className="hist-legend">
                    <span><strong className="ok-text">{30 - missedDays} days SLA met</strong></span>
                    {missedDays > 0 && <span><strong className="bad-text">{missedDays} {missedDays === 1 ? 'day' : 'days'} SLA missed</strong></span>}
                  </div>
                </div>
                <div className="hist-strip" role="img" aria-label={`${30 - missedDays} days SLA met, ${missedDays} days SLA missed`}>
                  {days.map((miss, i) => (
                    <div key={i} className={`hist-day${miss ? ' miss' : ''}`} />
                  ))}
                </div>
                <p className="card-sub">
                  First seen {formatDateTime(group.first_seen)} · {group.members.length} open {plural(group.members.length, 'result')}.
                </p>
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">User</th>
                      <th scope="col">Age</th>
                      <th scope="col">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.members.map((m) => (
                      <tr key={m.finding_id}>
                        <td><strong>{m.person.name}</strong></td>
                        <td>{formatAge(m.age_minutes)}</td>
                        <td>{group.phase === 'stuck' ? 'SLA missed' : 'SLA met'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )
          })()}
        </div>

        <div className="rcp-side">
          <section className="card rcp-card" aria-labelledby="rcp-details">
            <h2 className="rcp-label" id="rcp-details">
              Details
            </h2>
            <dl className="rcp-dl">
              <dt>Owner</dt>
              <dd>
                {owner ?? <span className="muted">Unassigned</span>}
                {canWrite && (
                  <>
                    {' · '}
                    <button type="button" className="link-btn" onClick={() => setDialog('assign')}>
                      Assign
                    </button>
                  </>
                )}
              </dd>
              <dt>Baseline</dt>
              <dd>{group.baseline_id === 'no-baseline' ? 'None' : group.baseline_id}</dd>
              {group.sla_minutes != null && (
                <>
                  <dt>SLA</dt>
                  <dd>{group.sla_minutes} min</dd>
                </>
              )}
              <dt>Chain</dt>
              <dd>{group.chain}</dd>
              <dt>First seen</dt>
              <dd>{formatDateTime(group.first_seen)}</dd>
              <dt>Vendor status</dt>
              <dd>{group.vendor_incident ? group.vendor_incident.title : `No incident for ${appName(group.app)}`}</dd>
              <dt>Tickets and messages</dt>
              <dd>
                {(group.links ?? []).length === 0 ? (
                  <span className="muted">None</span>
                ) : (
                  <ul className="rcp-links">
                    {(group.links ?? []).map((link) => {
                      const href = safeHttpUrl(link.url)
                      return (
                        <li key={link.id}>
                          {href ? (
                            <a href={href} target="_blank" rel="noreferrer noopener" title={`Added by ${link.added_by}`}>
                              {link.label} ↗
                            </a>
                          ) : (
                            <span title={`Added by ${link.added_by}`}>{link.label}</span>
                          )}
                        {canWrite && (
                          <button
                            type="button"
                            className="btn small ghost"
                            aria-label={`Remove the link ${link.label}`}
                            onClick={() =>
                              void api
                                .removeRootCauseLink(group.id, link.id)
                                .then(() => {
                                  onNotify('ok', `You removed the link ${link.label}`)
                                  setReload((n) => n + 1)
                                })
                                .catch((err) => onNotify('error', errorMessage(err)))
                            }
                          >
                            Remove
                          </button>
                        )}
                      </li>
                      )
                    })}
                  </ul>
                )}
                {canWrite && (
                  <button type="button" className="btn small" onClick={() => setLinking(true)}>
                    Add a link
                  </button>
                )}
              </dd>
            </dl>
          </section>
        </div>
      </div>

      {dialog && (
        <ActionDialog
          kind={dialog}
          target="issue"
          subject={groupTitle(group)}
          scopeNote={`This applies to the ${plural(group.blast_radius.affected, 'finding')} in this issue. A user who joins this issue later starts as open.`}
          initialAssignee={group.assignees.length === 1 ? group.assignees[0] : ''}
          onClose={() => setDialog(null)}
          onSubmit={(values) => perform(dialog, values)}
        />
      )}
      {linking && (
        <LinkDialog
          onClose={() => setLinking(false)}
          onSave={async (url, linkLabel) => {
            await api.addRootCauseLink(group.id, { url, label: linkLabel })
            onNotify('ok', 'You added the link')
            setLinking(false)
            setReload((n) => n + 1)
          }}
          onError={(text) => onNotify('error', text)}
        />
      )}
      {addToBaseline && (
        <AddToBaselineDialog
          findingId={group.members[0].finding_id}
          scopeNote={
            group.members.length > 1
              ? `${group.members.length} people keep this access. The options are for ${group.members[0].person.name}; the change applies to each person the chosen baseline matches.`
              : undefined
          }
          onClose={() => setAddToBaseline(false)}
          onMuteInstead={() => {
            setAddToBaseline(false)
            setDialog('mute')
          }}
          onDone={(text) => {
            setAddToBaseline(false)
            onNotify('ok', text)
            setReload((n) => n + 1)
            onMutated()
          }}
          onError={(text) => onNotify('error', text)}
        />
      )}
    </div>
  )
}
