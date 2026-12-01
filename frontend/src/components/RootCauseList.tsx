import { useEffect, useState } from 'react'
import type { MouseEvent } from 'react'
import { api, errorMessage } from '../api'
import { formatAge, formatRelative, searchKey } from '../format'
import { appLabel, plural } from '../labels'
import { buildPath } from '../router'
import { ACTION_LABEL, DONE, groupActions, groupEffect, groupTitle } from '../rootCause'
import { toolForApp } from '../tools'
import type { ActionKind, FilterCounts, FindingGroup, FindingGroupsResponse, IssueTab, Product, TriagePhase } from '../types'
import { ActionDialog } from './ActionDialog'
import { RowMenu } from './RowMenu'
import { StatusChip, TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'
import { EmptyState } from './EmptyState'

type DialogKind = Exclude<ActionKind, 'reopen'>

/** Search: title, group, step, app, and the people's names and emails. */
function matches(group: FindingGroup, q: string): boolean {
  const needle = searchKey(q.trim())
  if (!needle) return true
  const hay = [
    groupTitle(group), group.group, group.root.name, appLabel(group.app), group.baseline_id,
    ...group.members.flatMap((m) => [m.person.name, m.person.email ?? '', m.hop.name]),
  ]
  return hay.some((text) => searchKey(text).includes(needle))
}

type SortCol = 'issue' | 'app' | 'users' | 'status' | 'age' | 'owner'
type SortDir = 'asc' | 'desc'

const NON_USER_RISK_TYPES = new Set([
  'import_safeguard_stop',
  'app_deactivation_off',
  'mapping_group_expression',
  'custom_type_attribute',
  'app_owner_left',
])

function isNonUserRisk(group: FindingGroup): boolean {
  return (
    group.kind === 'connector_stale' ||
    (group.members.length > 0 &&
      group.members.every((m) => m.person.id.startsWith('config:') || m.person.id.startsWith('connector:'))) ||
    NON_USER_RISK_TYPES.has(group.type_id ?? '')
  )
}

function riskCategoryOf(group: FindingGroup): string {
  const key = group.type_id ?? group.kind
  if (['group_self_join', 'mapping_group_expression', 'group_external_members', 'unexplained_member'].includes(key)) {
    return 'rules'
  }
  if (['active_after_termination', 'termination_lag', 'admin_role', 'unmanaged_account', 'duplicate_app_accounts', 'duplicate_people', 'email_mismatch'].includes(key)) {
    return 'users'
  }
  if (['app_deactivation_off', 'app_owner_left', 'connector_stale'].includes(key)) {
    return 'apps'
  }
  if (['custom_type_attribute', 'import_safeguard_stop'].includes(key)) {
    return 'idp_limits'
  }
  return group.kind === 'directory_config' ? 'idp_limits' : 'rules'
}

function phaseRank(phase: TriagePhase | undefined): number {
  if (phase === 'stuck') return 0
  if (phase === 'transient') return 1
  return 2
}

function ownerName(group: FindingGroup): string {
  return group.assignees.length ? group.assignees.join(', ') : ''
}

function compareGroups(a: FindingGroup, b: FindingGroup, col: SortCol, dir: SortDir, risks: boolean): number {
  const sign = dir === 'asc' ? 1 : -1
  switch (col) {
    case 'issue':
      return sign * groupTitle(a).localeCompare(groupTitle(b))
    case 'app':
      return sign * appLabel(a.app).localeCompare(appLabel(b.app))
    case 'users':
      return sign * (a.blast_radius.affected - b.blast_radius.affected)
    case 'status': {
      const rankDiff = phaseRank(a.phase) - phaseRank(b.phase)
      if (rankDiff !== 0) return sign * rankDiff
      return sign * a.status.localeCompare(b.status)
    }
    case 'owner':
      return sign * ownerName(a).localeCompare(ownerName(b))
    case 'age':
    default: {
      if (!risks) {
        const phaseDiff = phaseRank(a.phase) - phaseRank(b.phase)
        if (phaseDiff !== 0) return dir === 'desc' ? phaseDiff : -phaseDiff
      }
      return sign * (a.oldest_age_minutes - b.oldest_age_minutes)
    }
  }
}

/** Age against the SLA: past it ("2h 14m · 2.2×"), inside it ("52m of 60"), or no SLA. */
export function SlaAge({ group }: { group: FindingGroup }) {
  const age = group.oldest_age_minutes
  const sla = group.sla_minutes
  if (!sla || group.phase === 'no_sla') {
    return <span className="rc-age muted">Found {formatRelative(group.first_seen)}</span>
  }
  const ratio = age / sla
  const stuck = group.phase === 'stuck'
  return (
    <span className="rc-age sla-age" title={`Oldest: ${formatAge(age)}. SLA: ${formatAge(sla)}.`}>
      <span className={`sla-bar ${stuck ? 'over' : 'inside'}`} aria-hidden="true">
        <span style={{ width: `${Math.min(100, Math.round(ratio * 100))}%` }} />
      </span>
      <strong>{formatAge(age)}</strong>
      <span className="muted">{stuck ? ` · ${ratio.toFixed(1)}×` : ` of ${sla}`}</span>
    </span>
  )
}

interface RootCauseListProps {
  version: number
  status: string
  severity: string
  app: string
  apps?: string[]
  riskCategories?: string[]
  ownerFilter?: string[]
  /** Search text: person, group or step. */
  q?: string
  onCount: (total: number, counts?: FilterCounts) => void
  onSummary?: (summary: { stuck: number; stuckPeople: number; transient: number; transientPeople: number; total: number }) => void
  /** M2: the Breaks tab (phase sections) or the Risks tab (no SLA, no sections). */
  issues?: IssueTab
  /** M8: active or mover breaks. */
  lifecycle?: 'active' | 'mover' | 'all'
  /** What an empty tab says when no filter is on. */
  emptyText?: string
  product?: Product
  /** IdP person id: only root causes that include this person. */
  person?: string
  /** Only root causes assigned to me. */
  mine?: boolean
  /** Open the root cause page (/findings/rc/<id>). */
  onOpenRootCause: (id: string) => void
  canWrite?: boolean
  onNotify?: (kind: 'ok' | 'error', text: string) => void
  onMutated?: () => void
}

/** The root causes by phase, as a table. A row opens the root cause page. */
export function RootCauseList({
  version,
  status,
  severity,
  app,
  apps = [],
  riskCategories = [],
  ownerFilter = [],
  q = '',
  onCount,
  onSummary,
  issues = 'breaks',
  lifecycle = 'all',
  emptyText,
  product = 'baseline',
  person,
  mine = false,
  onOpenRootCause,
  canWrite = false,
  onNotify,
  onMutated,
}: RootCauseListProps) {
  const [data, setData] = useState<FindingGroupsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [dialog, setDialog] = useState<{ group: FindingGroup; kind: DialogKind } | null>(null)
  const [sortCol, setSortCol] = useState<SortCol>('age')
  const [sortDir, setSortDir] = useState<SortDir>('desc')

  const toggleSort = (col: SortCol) => {
    if (sortCol === col) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortCol(col)
      setSortDir(col === 'age' || col === 'users' ? 'desc' : 'asc')
    }
  }

  useEffect(() => {
    let cancelled = false
    api
      .findingGroups({
        status,
        severity: severity === 'all' ? undefined : severity,
        app: app === 'all' ? undefined : app,
        product,
        person,
        mine: mine ? 'true' : undefined,
        issues,
        lifecycle,
      })
      .then((body) => {
        if (cancelled) return
        setData(body)
        setError(null)
        onCount(body.total, body.counts)
        if (onSummary) {
          const stuckGroups = body.groups.filter((g) => g.phase === 'stuck')
          const transientGroups = body.groups.filter((g) => g.phase === 'transient')
          onSummary({
            stuck: stuckGroups.length,
            stuckPeople: stuckGroups.reduce((s, g) => s + g.blast_radius.affected, 0),
            transient: transientGroups.length,
            transientPeople: transientGroups.reduce((s, g) => s + g.blast_radius.affected, 0),
            total: body.total,
          })
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [status, severity, app, version, reload, onCount, onSummary, product, person, mine, issues, lifecycle])

  const perform = async (
    group: FindingGroup,
    kind: ActionKind,
    values?: { assignee?: string; note?: string; minutes?: number },
  ) => {
    try {
      await api.groupAction(group.id, kind, values)
      onNotify?.('ok', `${DONE[kind]}: ${groupTitle(group)}`)
      setDialog(null)
      setReload((n) => n + 1)
      onMutated?.()
    } catch (err) {
      onNotify?.('error', errorMessage(err))
      throw err
    }
  }

  if (error && !data) {
    return (
      <div className="error-box">
        <span>{error}</span>
        <button type="button" className="btn small" onClick={() => setReload((n) => n + 1)}>
          Try again
        </button>
      </div>
    )
  }
  if (!data) return <div className="panel-state">Loading issues…</div>
  const risks = issues === 'risks'
  const shown = data.groups
    .filter((g) => matches(g, q))
    .filter((g) => apps.length === 0 || apps.includes(g.app))
    .filter((g) => !risks || riskCategories.length === 0 || riskCategories.includes(riskCategoryOf(g)))
    .filter((g) => {
      if (ownerFilter.length === 0) return true
      const hasOwner = Boolean(ownerName(g))
      const wantUnassigned = ownerFilter.includes('unassigned')
      const wantAssigned = ownerFilter.includes('assigned') || ownerFilter.includes('mine')
      if (wantUnassigned && !hasOwner) return true
      if (wantAssigned && hasOwner) return true
      return false
    })
    .slice()
    .sort((a, b) => compareGroups(a, b, sortCol, sortDir, risks))

  if (shown.length === 0) {
    const unfiltered = !q.trim() && severity === 'all' && app === 'all' && apps.length === 0 && status === 'open' && !person && !mine
    const text = q.trim()
      ? `No issues match these filters and "${q.trim()}".`
      : unfiltered && emptyText
        ? emptyText
        : 'No issues match these filters.'
    return <EmptyState filtered={text} />
  }

  const sections = [{ phase: 'no_sla' as TriagePhase, groups: shown }]
  const page = product === 'leavers' ? 'leaver-findings' : 'findings'

  // A click anywhere on the row opens the page, except on its own controls.
  const rowClick = (id: string) => (event: MouseEvent) => {
    if ((event.target as HTMLElement).closest('a, button, [role="menu"], [role="menuitem"]')) return
    onOpenRootCause(id)
  }

  const sortArrow = (col: SortCol) => (sortCol === col ? (sortDir === 'asc' ? ' ↑' : ' ↓') : '')
  const ariaSort = (col: SortCol): 'ascending' | 'descending' | 'none' =>
    sortCol === col ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'

  return (
    <>
      <div className="rc-table" role="table" aria-label="Issues">
        <div className="rc-grid rc-grid-head" role="row">
          <span role="columnheader" aria-sort={ariaSort('issue')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'issue' ? ' active' : ''}`} onClick={() => toggleSort('issue')}>
              Test / Issue{sortArrow('issue')}
            </button>
          </span>
          <span role="columnheader" aria-sort={ariaSort('app')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'app' ? ' active' : ''}`} onClick={() => toggleSort('app')}>
              App{sortArrow('app')}
            </button>
          </span>
          <span role="columnheader" aria-sort={ariaSort('users')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'users' ? ' active' : ''}`} onClick={() => toggleSort('users')}>
              Users{sortArrow('users')}
            </button>
          </span>
          <span role="columnheader" aria-sort={ariaSort('status')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'status' ? ' active' : ''}`} onClick={() => toggleSort('status')}>
              Status{sortArrow('status')}
            </button>
          </span>
          <span role="columnheader" aria-sort={ariaSort('age')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'age' ? ' active' : ''}`} onClick={() => toggleSort('age')}>
              {risks ? 'Found' : 'Age / SLA'}{sortArrow('age')}
            </button>
          </span>
          <span role="columnheader" aria-sort={ariaSort('owner')}>
            <button type="button" className={`rc-sort-btn${sortCol === 'owner' ? ' active' : ''}`} onClick={() => toggleSort('owner')}>
              Owner{sortArrow('owner')}
            </button>
          </span>
          <span role="columnheader">
            <span className="sr-only">Actions</span>
          </span>
        </div>

        {sections.map((section) => {
          return (
            <div key={section.phase} className={`rc-section rc-phase-${section.phase}`} role="rowgroup">
              {section.groups.map((group) => {
                const owner = group.assignees.length ? group.assignees.join(', ') : null
                const actions = canWrite ? groupActions(group) : []
                return (
                  <div
                    key={group.id}
                    className="rc-grid rc-item"
                    role="row"
                    data-rc={group.id}
                    onClick={rowClick(group.id)}
                  >
                    <span role="cell" className="rc-text">
                      <span className="rc-title-line">
                        <a
                          className="rc-title rc-link"
                          title={groupTitle(group)}
                          href={buildPath(product, page, group.id)}
                          onClick={(event) => {
                            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
                              return
                            }
                            event.preventDefault()
                            onOpenRootCause(group.id)
                          }}
                        >
                          {groupTitle(group)}
                        </a>
                        {group.kind === 'stale_access' && (
                          <span className="pill neutral" title="A mover keeps this access from an old baseline">
                            Old access
                          </span>
                        )}
                      </span>
                      {/* One line (M3, principle 7); the full text is on the issue page. */}
                      <span className="rc-effect rc-one-line" title={groupEffect(group)}>
                        {groupEffect(group)}
                      </span>
                    </span>
                    <span role="cell" className="rc-app">
                      <ToolIcon tool={toolForApp(group.app)} size={16} />
                      {appLabel(group.app)}
                    </span>
                    <span role="cell" className="rc-blast">
                      {group.kind === 'connector_stale' || (risks && isNonUserRisk(group)) ? (
                        <span className="muted">—</span>
                      ) : risks ? (
                        <strong>{group.blast_radius.affected}</strong>
                      ) : (
                        <>
                          <strong>{group.blast_radius.affected}</strong>
                          <span className="muted"> of {group.blast_radius.expected}</span>
                        </>
                      )}
                    </span>
                    <span role="cell" className="rc-sev">
                      <TestStatusPill phase={group.phase} status={group.status} />
                      {/* With a status filter set, every row has that status: do not repeat it. */}
                      {status === 'all' && <StatusChip kind="status" value={group.status} />}
                    </span>
                    <span role="cell">
                      <SlaAge group={group} />
                    </span>
                    <span role="cell" className="rc-owner">
                      {owner ? (
                        <span>{owner}</span>
                      ) : canWrite ? (
                        <span>
                          <span className="muted">Unassigned · </span>
                          <button
                            type="button"
                            className="link-btn"
                            aria-label={`Assign ${groupTitle(group)}`}
                            onClick={() => setDialog({ group, kind: 'assign' })}
                          >
                            Assign
                          </button>
                        </span>
                      ) : (
                        <span className="muted">Unassigned</span>
                      )}
                    </span>
                    <span role="cell" className="rc-menu">
                      <RowMenu
                        label={`Actions for ${groupTitle(group)}`}
                        items={actions.map((kind) => ({
                          key: kind,
                          text: ACTION_LABEL[kind],
                          run: () => {
                            if (kind === 'reopen') void perform(group, 'reopen').catch(() => undefined)
                            else setDialog({ group, kind })
                          },
                        }))}
                      />
                    </span>
                  </div>
                )
              })}
            </div>
          )
        })}
      </div>

      {dialog && (
        <ActionDialog
          kind={dialog.kind}
          target="issue"
          subject={groupTitle(dialog.group)}
          scopeNote={`This applies to the ${plural(dialog.group.blast_radius.affected, 'finding')} in this issue. A person who joins this issue later starts as open.`}
          initialAssignee={dialog.group.assignees.length === 1 ? dialog.group.assignees[0] : ''}
          onClose={() => setDialog(null)}
          onSubmit={(values) => perform(dialog.group, dialog.kind, values)}
        />
      )}
    </>
  )
}
