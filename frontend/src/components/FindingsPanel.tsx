import { theIdp } from '../idp'
import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { searchKey } from '../format'
import { useFindings } from '../hooks'
import type { ActionKind, FilterCounts, Finding, IssueTab, Overview, PersonFilter, Product } from '../types'
import { ActionDialog } from './ActionDialog'
import { FindingsTable } from './FindingsTable'
import { RootCauseList } from './RootCauseList'
import { RootCausePage } from './RootCausePage'
import { AddToBaselineDialog } from './AddToBaselineDialog'
import { FilterMenu } from './FilterMenu'
import { FindingTypesPanel } from './FindingTypesPanel'
import { appLabel, label, plural } from '../labels'
import { useUrlParam } from '../router'
import { EmptyState } from './EmptyState'

interface FindingsPanelProps {
  version: number
  canWrite: boolean
  onOpenGrant: (grantId: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated: () => void
  me: string
  /** Which product's findings: Baseline Watch (default) or Leavers Watch. */
  product?: Product
  /** spec:write: the user can add a mover's kept access to a baseline. */
  canEditSpec?: boolean
  /** settings:write: the user can activate or deactivate tests. */
  canManageTests?: boolean
  /** From the people directory: show only this person's findings. */
  person?: PersonFilter | null
  onClearPerson?: () => void
  /** A root cause from the URL (/findings/rc/<id>): open it. */
  focusGroup?: string | null
  /** Open a finding type's page (Settings > Finding types). */
  onOpenFindingType?: (typeId: string) => void
  /** A signed-in person: "Assigned to me" is available. */
  signedIn?: boolean
  onFocusGroup?: (id: string | null) => void
}

type View = 'causes' | 'findings'

/** Search in the All findings view: person, group, step or app. */
function findingMatches(finding: Finding, q: string): boolean {
  const needle = searchKey(q.trim())
  if (!needle) return true
  const g = finding.grant
  const hay = [g?.person.name ?? '', g?.group ?? '', g ? appLabel(g.app) : '', finding.hop.name, label('kind', finding.kind)]
  return hay.some((text) => searchKey(text).includes(needle))
}

const ACTION_DONE: Record<ActionKind, string> = {
  acknowledge: 'Acknowledged',
  mute: 'Muted',
  assign: 'Assigned',
  reopen: 'Opened again',
}

export function FindingsPanel({
  version,
  canWrite,
  onOpenGrant,
  onNotify,
  onMutated,
  me,
  product = 'baseline',
  canEditSpec = false,
  canManageTests = false,
  person = null,
  onClearPerson,
  focusGroup = null,
  onFocusGroup,
  signedIn = false,
  onOpenFindingType,
}: FindingsPanelProps) {
  const [addFor, setAddFor] = useState<Finding | null>(null)
  // Filters live in the URL, so a link or a refresh keeps them.
  const [viewParam] = useUrlParam('view', 'causes')
  const view: View = focusGroup ? 'causes' : (viewParam as View)
  const [status, setStatus] = useUrlParam('status', 'open')
  const [severity, setSeverity] = useUrlParam('severity', 'all')
  const [app, setApp] = useUrlParam('app', 'all')
  const [q, setQ] = useUrlParam('q', '')
  const [mineParam, setMineParam] = useUrlParam('mine', '')
  const mine = signedIn && mineParam === '1'
  // M8: Active or Movers (the page's lifecycle filter); leavers are their own view.
  const [lifecycleParam, setLifecycleParam] = useUrlParam('lifecycle', 'active')
  const lifecycle: 'active' | 'mover' | 'all' =
    product === 'leavers' || lifecycleParam === 'all' || lifecycleParam === 'leavers'
      ? 'all'
      : lifecycleParam === 'movers'
        ? 'mover'
        : 'active'
  const [statusMenu, setStatusMenu] = useState<string[]>(['needs_attention'])
  const [lifecycleMenu, setLifecycleMenu] = useState<string[]>(() =>
    product === 'leavers' ? ['leaver'] : lifecycleParam === 'movers' ? ['mover'] : ['active'],
  )
  // M2: Breaks (access; an SLA runs) and Risks (configuration and accounts).
  const [issuesParam, setIssuesParam] = useUrlParam('issues', 'breaks')
  const issues: IssueTab = issuesParam === 'risks' ? 'risks' : 'breaks'
  const [riskMenu, setRiskMenu] = useState<string[]>(() =>
    issuesParam === 'risks' ? ['rules', 'users', 'apps', 'idp_limits'] : [],
  )
  const [ownerMenu, setOwnerMenu] = useState<string[]>(() => (mine ? ['mine'] : []))
  const [appMenu, setAppMenu] = useState<string[]>(() => (app !== 'all' ? [app] : []))
  const [overview, setOverview] = useState<Overview | null>(null)
  const [listSummary, setListSummary] = useState<{
    stuck: number
    stuckPeople: number
    transient: number
    transientPeople: number
    total: number
  } | null>(null)
  const [causeCount, setCauseCount] = useState(0)
  const [causeCounts, setCauseCounts] = useState<FilterCounts | undefined>(undefined)
  const [dialog, setDialog] = useState<{
    finding: Finding
    kind: Exclude<ActionKind, 'reopen'>
  } | null>(null)

  const { data, error, loading, reload } = useFindings(
    { status, severity, kind: 'all', app, product, person: person?.id ?? undefined, mine, issues, lifecycle },
    version,
  )

  useEffect(() => {
    let cancelled = false
    api
      .overview(product)
      .then((body) => {
        if (!cancelled) setOverview(body)
      })
      .catch(() => {
        if (!cancelled) setOverview(null)
      })
    return () => {
      cancelled = true
    }
  }, [product, version])

  // Each tab's count is a number of issues, in both views (one meaning).
  const [tabCounts, setTabCounts] = useState<{ breaks: number; risks: number } | null>(null)
  useEffect(() => {
    let cancelled = false
    api
      .findingGroups({ status, product, person: person?.id ?? undefined, mine: mine ? 'true' : undefined, issues: 'all', lifecycle })
      .then((body) => {
        if (!cancelled) setTabCounts(body.issues ?? null)
      })
      .catch(() => {
        if (!cancelled) setTabCounts(null)
      })
    return () => {
      cancelled = true
    }
  }, [status, product, person, mine, version, lifecycle])

  const onCount = useCallback((total: number, counts?: FilterCounts) => {
    setCauseCount(total)
    setCauseCounts(counts)
  }, [])
  const onSummary = useCallback(
    (summary: { stuck: number; stuckPeople: number; transient: number; transientPeople: number; total: number }) => {
      setListSummary(summary)
    },
    [],
  )
  const counts = view === 'causes' ? causeCounts : data?.counts
  const shownFindings = (data?.findings ?? []).filter((f) => findingMatches(f, q))
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [bulkAssignee, setBulkAssignee] = useState('')
  const [bulkBusy, setBulkBusy] = useState(false)

  const toggle = (id: string, on: boolean) =>
    setSelected((current) => {
      const next = new Set(current)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })

  const runBulk = async (action: ActionKind) => {
    if (action === 'assign' && !bulkAssignee.trim()) {
      onNotify('error', 'Write an assignee before you assign.')
      return
    }
    setBulkBusy(true)
    try {
      const result = await api.bulkFindings({
        finding_ids: [...selected],
        action,
        assignee: action === 'assign' || action === 'acknowledge' ? bulkAssignee.trim() || undefined : undefined,
        minutes: action === 'mute' ? 240 : undefined,
      })
      onNotify(
        'ok',
        `${ACTION_DONE[action]}: ${result.changed} ${result.changed === 1 ? 'finding' : 'findings'}` +
          (result.skipped
            ? `. ${result.skipped} did not have a status for this action.`
            : ''),
      )
      setSelected(new Set())
      onMutated()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBulkBusy(false)
    }
  }

  const perform = async (
    kind: ActionKind,
    finding: Finding,
    values: { assignee?: string; note?: string; minutes?: number },
  ) => {
    try {
      let updated: Finding
      if (kind === 'acknowledge') {
        updated = await api.acknowledge(finding.id, {
          assignee: values.assignee,
          note: values.note,
        })
      } else if (kind === 'mute') {
        updated = await api.mute(finding.id, {
          minutes: values.minutes ?? 240,
          note: values.note,
        })
      } else if (kind === 'assign') {
        updated = await api.assign(finding.id, {
          assignee: values.assignee ?? '',
        })
      } else {
        updated = await api.reopen(finding.id)
      }
      onNotify(
        'ok',
        `${ACTION_DONE[kind]}: ${updated.grant?.person.name ?? 'finding'}`,
      )
      setDialog(null)
      onMutated()
    } catch (actionError) {
      onNotify('error', errorMessage(actionError))
      throw actionError
    }
  }

  // A root cause in the URL is its own page (design critique, Next 10).
  if (focusGroup) {
    return (
      <RootCausePage
        groupId={focusGroup}
        product={product}
        version={version}
        canWrite={canWrite}
        canEditSpec={canEditSpec}
        me={me}
        onBack={() => onFocusGroup?.(null)}
        onOpenGrant={onOpenGrant}
        onOpenRootCause={(id) => onFocusGroup?.(id)}
        onNotify={onNotify}
        onMutated={onMutated}
        onOpenFindingType={onOpenFindingType}
        />
    )
  }

  const slaMinutes = overview?.sla_minutes ?? 60
  const stuckCount = issues === 'risks' ? (overview?.needs_action?.stuck ?? 0) : (listSummary?.stuck ?? overview?.needs_action?.stuck ?? 0)
  const stuckPeople = issues === 'risks' ? (overview?.needs_action?.people ?? 0) : (listSummary?.stuckPeople ?? overview?.needs_action?.people ?? 0)
  const transientCount = issues === 'risks' ? (overview?.needs_action?.transient ?? 0) : (listSummary?.transient ?? overview?.needs_action?.transient ?? 0)
  const transientPeople = issues === 'risks' ? transientCount : (listSummary?.transientPeople ?? transientCount)
  const risksCount = issues === 'risks' ? causeCount : (tabCounts?.risks ?? overview?.needs_action?.risks_open ?? 0)
  const passingCount = overview?.grants.by_result.conformant ?? 0
  const totalExpected = overview?.grants.total ?? 0
  const appOptions = Object.keys(counts?.app ?? {})
    .filter((k) => (counts?.app[k] ?? 0) > 0 || appMenu.includes(k))
    .map((k) => ({ value: k, label: appLabel(k), count: counts?.app[k] }))

  const hasCustomFilters =
    severity !== 'all' ||
    app !== 'all' ||
    appMenu.length > 0 ||
    q.trim() !== '' ||
    ownerMenu.length > 0 ||
    issues === 'risks' ||
    statusMenu.length !== 1 ||
    statusMenu[0] !== 'needs_attention'

  const clearAllFilters = () => {
    setSeverity('all')
    setApp('all')
    setAppMenu([])
    setQ('')
    setStatusMenu(['needs_attention'])
    setStatus('open')
    setLifecycleMenu([product === 'leavers' ? 'leaver' : 'active'])
    setLifecycleParam(product === 'leavers' ? 'leavers' : 'active')
    setRiskMenu([])
    setIssuesParam('breaks')
    setOwnerMenu([])
    setMineParam('')
  }

  return (
    <>
      {!person && (
        <div className="kpis" role="region" aria-label="Test summary">
          <div className="card kpi">
            <div className="kpi-label">Failing · Past the SLA</div>
            <div className="kpi-value bad">{stuckCount}</div>
            <div className="kpi-sub">
              {issues === 'risks'
                ? 'Hidden by Risks filter'
                : `${plural(stuckPeople, 'user')} waiting past ${slaMinutes} min`}
            </div>
          </div>
          <div className="card kpi">
            <div className="kpi-label">Failing · Inside the SLA</div>
            <div className="kpi-value warn">{transientCount}</div>
            <div className="kpi-sub">
              {issues === 'risks'
                ? 'Hidden by Risks filter'
                : `${plural(transientPeople, 'user')} · can still arrive`}
            </div>
          </div>
          <div className="card kpi">
            <div className="kpi-label">Configuration risks</div>
            <div className="kpi-value">{risksCount}</div>
            <div className="kpi-sub">
              {issues === 'risks' ? `${plural(risksCount, 'open risk')}` : 'Hidden by Risks filter'}
            </div>
          </div>
          <div className="card kpi">
            <div className="kpi-label">Passing</div>
            <div className="kpi-value ok">{passingCount}</div>
            <div className="kpi-sub">Across {totalExpected} expected access items</div>
          </div>
        </div>
      )}

    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Tests</h2>
        <span className="card-sub">
          {issues === 'risks'
            ? 'Configuration and account risks that can cause missing access or a leak.'
            : 'Continuous access checks run on every sync.'}
        </span>
        <span className="count">{view === 'causes' ? causeCount : (data?.total ?? 0)}</span>
      </div>

      {person && (
        <div className="person-filter" role="status">
          <span>
            Findings for <strong>{person.name}</strong>
            {person.email && <span className="list-sub"> · {person.email}</span>}
          </span>
          {onClearPerson && (
            <button type="button" className="btn ghost small" onClick={onClearPerson}>
              Show everyone
            </button>
          )}
        </div>
      )}

      {person && !person.id ? (
        <div className="empty">
          {person.notInIdp
            ? `${person.email || person.name} is not in ${theIdp()}, so no baseline applies. Remove the app account or add the user to ${theIdp()}.`
            : `No expected access or issues for ${person.name}.`}
        </div>
      ) : (
      <>
      <div className="toolbar">
        <FilterMenu
          label="Status"
          options={[
            { value: 'needs_attention', label: 'Needs attention' },
            { value: 'acknowledged', label: 'Acknowledged' },
            { value: 'muted', label: 'Muted' },
            { value: 'passing', label: 'Passing' },
            { value: 'not_provable', label: 'Not provable' },
          ]}
          selected={statusMenu}
          onChange={(next) => {
            setStatusMenu(next)
            if (next.length === 1 && next[0] === 'passing') setStatus('closed')
            else if (next.length === 1 && next[0] === 'acknowledged') setStatus('acknowledged')
            else if (next.length === 1 && next[0] === 'muted') setStatus('muted')
            else if (next.length === 1 && next[0] === 'needs_attention') setStatus('open')
            else if (next.length > 0) setStatus('all')
            else setStatus('open')
          }}
        />

        <FilterMenu
          label="Lifecycle"
          options={[
            { value: 'active', label: 'Active access' },
            { value: 'mover', label: 'Movers' },
            { value: 'leaver', label: 'Leavers' },
          ]}
          selected={issues === 'risks' ? [] : lifecycleMenu}
          onChange={(next) => {
            setLifecycleMenu(next)
            setRiskMenu([])
            setIssuesParam('breaks')
            if (next.length === 1 && next[0] === 'mover') setLifecycleParam('movers')
            else if (next.length === 1 && next[0] === 'active') setLifecycleParam('active')
            else setLifecycleParam('all')
          }}
        />

        <FilterMenu
          label="Risks"
          options={[
            { value: 'rules', label: 'Rules and groups' },
            { value: 'users', label: 'Users and accounts' },
            { value: 'apps', label: 'Apps and keys' },
            { value: 'idp_limits', label: `${theIdp()} limits` },
          ]}
          selected={issues === 'risks' ? (riskMenu.length > 0 ? riskMenu : ['rules', 'users', 'apps', 'idp_limits']) : []}
          onChange={(next) => {
            setRiskMenu(next)
            if (next.length > 0) setIssuesParam('risks')
            else setIssuesParam('breaks')
          }}
        />

        <FilterMenu
          label="Owner"
          options={[
            { value: 'unassigned', label: 'Unassigned' },
            { value: 'assigned', label: 'Assigned' },
            ...(signedIn ? [{ value: 'mine', label: 'Assigned to me' }] : []),
          ]}
          selected={ownerMenu}
          onChange={(next) => {
            setOwnerMenu(next)
            setMineParam(next.includes('mine') ? '1' : '')
          }}
        />

        <FilterMenu
          label="App"
          options={appOptions}
          selected={appMenu}
          onChange={(next) => {
            setAppMenu(next)
            setApp(next.length === 1 ? next[0] : 'all')
          }}
        />

        <label className="field search-field">
          <span>Search</span>
          <input
            type="search"
            value={q}
            onChange={(event) => setQ(event.target.value)}
            placeholder="Search test, user or group…"
            aria-label="Search tests by user, group or step"
          />
        </label>

        {hasCustomFilters && (
          <button type="button" className="link-btn" onClick={clearAllFilters}>
            Clear filters
          </button>
        )}
      </div>

      {view === 'causes' && (
        <div className="rc-wrap">
          <RootCauseList
            version={version}
            status={status}
            severity={severity}
            app={app}
            apps={appMenu}
            riskCategories={riskMenu}
            ownerFilter={ownerMenu}
            q={q}
            onCount={onCount}
            onSummary={onSummary}
            issues={issues}
            emptyText={
              issues === 'breaks'
                ? 'No failing checks. All access matches baselines or is within SLA.'
                : 'No configuration risks detected.'
            }
            lifecycle={lifecycle}
            product={product}
            person={person?.id ?? undefined}
            mine={mine}
            onOpenRootCause={(id) => onFocusGroup?.(id)}
            canWrite={canWrite}
            onNotify={onNotify}
            onMutated={onMutated}
          />
        </div>
      )}

      {view === 'findings' && error && (
        <div className="error-box">
          <span>{error}</span>
          <button type="button" className="btn small" onClick={reload}>
            Try again
          </button>
        </div>
      )}

      {view === 'findings' && !data && loading && (
        <div className="panel-state">Loading tests…</div>
      )}

      {view === 'findings' && data && shownFindings.length === 0 && (
        <EmptyState
          filtered={
            person
              ? `${person.name} has no findings that agree with these filters.`
              : q.trim()
                ? `No findings agree with these filters and the search "${q.trim()}".`
                : 'No findings agree with these filters.'
          }
        />
      )}

      {view === 'findings' && data && shownFindings.length > 0 && (
        <FindingsTable
          shownFindings={shownFindings}
          status={status}
          canWrite={canWrite}
          canEditSpec={canEditSpec}
          selected={selected}
          setSelected={setSelected}
          toggle={toggle}
          bulkAssignee={bulkAssignee}
          setBulkAssignee={setBulkAssignee}
          bulkBusy={bulkBusy}
          runBulk={runBulk}
          onOpenGrant={onOpenGrant}
          perform={perform}
          onOpenActionDialog={(finding, kind) => setDialog({ finding, kind })}
          onOpenAddBaseline={setAddFor}
        />
      )}
      </>
      )}

      {addFor && (
        <AddToBaselineDialog
          findingId={addFor.id}
          onClose={() => setAddFor(null)}
          onMuteInstead={() => {
            setDialog({ finding: addFor, kind: 'mute' })
            setAddFor(null)
          }}
          onDone={(text) => {
            setAddFor(null)
            onNotify('ok', text)
            onMutated()
          }}
          onError={(text) => onNotify('error', text)}
        />
      )}

      {dialog && (
        <ActionDialog
          kind={dialog.kind}
          target="finding"
          subject={`${dialog.finding.grant?.person.name ?? 'This grant'} · ${label(
            'kind',
            dialog.finding.kind,
          )} · ${dialog.finding.hop.name}`}
          initialAssignee={dialog.finding.assignee}
          initialNote={dialog.finding.note}
          onClose={() => setDialog(null)}
          onSubmit={(values) => perform(dialog.kind, dialog.finding, values)}
        />
      )}
    </section>

    {!person && product !== 'leavers' && (
      <FindingTypesPanel
        version={version}
        canWrite={canManageTests}
        onOpen={(id) => onOpenFindingType?.(id)}
        onNotify={onNotify}
        onChanged={onMutated}
      />
    )}
    </>
  )
}
