import { useEffect, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@ui-sdk/react/menu'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@ui-sdk/react/tabs'
import { ApiError, api, errorMessage } from '../api'
import { getSlot } from '../extensions'
import { formatDateTime, formatGraceDuration, formatRelative, initials } from '../format'
import { baselineName, plural } from '../labels'
import { DONE, appName, groupActions, groupTitle } from '../rootCause'
import { buildPath, inApp } from '../router'
import { subjectHref, subjectKey } from '../subject'
import { toolForApp } from '../tools'
import type {
  ActionKind,
  FindingGroup,
  FindingGroupMember,
  PassingMember,
  PersonFilter,
  Product,
  TestEvidenceRun,
} from '../types'
import { safeHttpUrl } from '../url'
import { ActionDialog } from './ActionDialog'
import { AddToBaselineDialog } from './AddToBaselineDialog'
import { HowToFixDrawer } from './HowToFixDrawer'
import { LinkDialog } from './LinkDialog'
import { RawResponse } from './RawResponse'
import { StatusChip, TestStatusPill } from './StatusChip'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

type DialogKind = Exclude<ActionKind, 'reopen'>
type SectionTab = 'results' | 'evidence' | 'history'
type ResultFilter = 'all' | 'failing' | 'pending' | 'passing'

interface RootCausePageProps {
  groupId: string
  product: Product
  version: number
  canWrite: boolean
  canEditSpec: boolean
  canManageTests?: boolean
  canRetest?: boolean
  hasFeature?: (feature: string) => boolean
  me: string
  onBack: () => void
  onOpenGrant: (grantId: string) => void
  onOpenRootCause: (id: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated: () => void
  onOpenFindingType?: (typeId: string) => void
  onOpenGracePeriods?: (focusKey?: string | null, fromGroupId?: string | null) => void
  person?: PersonFilter | null
  onClearPerson?: () => void
}

type UnifiedResultRow =
  | { kind: 'failing'; key: string; member: FindingGroupMember }
  | { kind: 'pending'; key: string; member: FindingGroupMember }
  | { kind: 'passing'; key: string; member: PassingMember }

function formatLifecycle(lc?: string | null): string {
  if (!lc) return '—'
  if (lc === 'active' || lc === 'mover' || lc === 'config' || lc === 'unexplained') return 'Active'
  if (lc === 'leaver') return 'Leaver'
  if (lc === 'unmanaged') return 'Unmanaged'
  return lc
}

export function RootCausePage({
  groupId,
  product,
  version,
  canWrite,
  canEditSpec,
  canManageTests = false,
  canRetest = false,
  hasFeature = () => false,
  me: _me,
  onBack,
  onOpenGrant,
  onOpenRootCause: _onOpenRootCause,
  onNotify,
  onMutated,
  onOpenGracePeriods,
  person,
  onClearPerson,
}: RootCausePageProps) {
  const personSeed = person ? (person.email || person.name || person.id || '') : ''
  const [group, setGroup] = useState<FindingGroup | null>(null)
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null)
  const [reload, setReload] = useState(0)
  const [retesting, setRetesting] = useState(false)
  const [section, setSection] = useState<SectionTab>('results')
  const [resultFilter, setResultFilter] = useState<ResultFilter>('all')
  const [memberQuery, setMemberQuery] = useState(personSeed)
  const [seededKey, setSeededKey] = useState(`${groupId}:${personSeed}`)
  const [memberLimit, setMemberLimit] = useState(50)
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)
  const [dialog, setDialog] = useState<DialogKind | null>(null)
  const [addToBaseline, setAddToBaseline] = useState(false)
  const [linking, setLinking] = useState(false)
  const [waiverOpen, setWaiverOpen] = useState(false)
  const [toggling, setToggling] = useState(false)
  const [fixOpen, setFixOpen] = useState(false)

  const currentSeedKey = `${groupId}:${personSeed}`
  if (currentSeedKey !== seededKey) {
    setSeededKey(currentSeedKey)
    setMemberQuery(personSeed)
    setMemberLimit(50)
  }

  useEffect(() => {
    let cancelled = false
    api
      .findingGroup(groupId)
      .then((body) => {
        if (cancelled) return
        setGroup(body)
        setMemberLimit(50)
        setSelectedRunId(body.evidence_runs?.[0]?.run_id ?? null)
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
              ? 'This test issue is closed, or it does not exist. Open issues close as soon as expected state is verified.'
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
        <div className="panel-state">Loading test…</div>
      </div>
    )
  }

  const isSyntheticTest = group.id.startsWith('access:') || group.id.startsWith('type:')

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

  const actions = isSyntheticTest ? [] : groupActions(group)
  const waiverSlot = !isSyntheticTest && canWrite && hasFeature('exceptions') ? getSlot('issue_waiver_dialog') : null
  const more: { key: string; text: string; run: () => void }[] = []
  if (canWrite && !isSyntheticTest) {
    if (waiverSlot) more.push({ key: 'waive', text: 'Accept the risk', run: () => setWaiverOpen(true) })
    if (actions.includes('mute')) more.push({ key: 'mute', text: 'Mute', run: () => setDialog('mute') })
    if (canEditSpec && group.kind === 'stale_access' && group.members.length > 0)
      more.push({ key: 'baseline', text: 'Add to baseline', run: () => setAddToBaseline(true) })
    if (actions.includes('reopen'))
      more.push({ key: 'reopen', text: 'Reopen', run: () => void perform('reopen').catch(() => undefined) })
    more.push({ key: 'link', text: 'Add ticket or message link', run: () => setLinking(true) })
  }

  const isNonUserMember = (m: FindingGroupMember) =>
    m.person.id.startsWith('config:') || m.person.id.startsWith('connector:')
  const affectedMembers = group.members.filter((m) => !isNonUserMember(m))
  const scopeMembers = group.members.filter(isNonUserMember)
  const failingMembers = affectedMembers.filter((m) => !m.pending)
  const pendingMembers = affectedMembers.filter((m) => Boolean(m.pending))
  const needle = memberQuery.trim().toLowerCase()

  const matchesMember = (m: FindingGroupMember) =>
    !needle ||
    (Boolean(person?.id) && needle === personSeed.toLowerCase() && m.person.id === person?.id) ||
    [
      m.person.id,
      m.person.name,
      m.person.email ?? '',
      formatLifecycle(m.lifecycle),
      m.baseline_id ?? '',
      m.resource ?? '',
      m.resource_type ?? '',
      m.group ?? '',
      m.detail ?? '',
      m.hop.name,
    ].some((s) => s.toLowerCase().includes(needle))

  const filteredFailing = failingMembers.filter(matchesMember)
  const filteredPending = pendingMembers.filter(matchesMember)

  const passingMembers = group.passing_members ?? []
  const passingCount = group.passing_count ?? passingMembers.length
  const totalResultsCount = affectedMembers.length + passingCount

  const filteredPassing = needle
    ? passingMembers.filter((pm) =>
        (Boolean(person?.id) && needle === personSeed.toLowerCase() && pm.person.id === person?.id) ||
        [
          pm.person.id,
          pm.person.name,
          pm.person.email ?? '',
          formatLifecycle(pm.lifecycle),
          pm.baseline_id,
          pm.resource ?? pm.group,
          pm.resource_type ?? '',
          pm.app,
        ].some((s) => s.toLowerCase().includes(needle)),
      )
    : passingMembers

  const combinedRows: UnifiedResultRow[] = [
    ...(resultFilter === 'all' || resultFilter === 'failing'
      ? filteredFailing.map((member): UnifiedResultRow => ({
          kind: 'failing',
          key: `fail:${member.finding_id}`,
          member,
        }))
      : []),
    ...(resultFilter === 'all' || resultFilter === 'pending'
      ? filteredPending.map((member): UnifiedResultRow => ({
          kind: 'pending',
          key: `pend:${member.finding_id}`,
          member,
        }))
      : []),
    ...(resultFilter === 'all' || resultFilter === 'passing'
      ? filteredPassing.map((member): UnifiedResultRow => ({
          kind: 'passing',
          key: `pass:${member.grant_id}`,
          member,
        }))
      : []),
  ]
  const visibleRows = combinedRows.slice(0, memberLimit)

  const owner = group.assignees.length ? group.assignees.join(', ') : null
  const links = group.links ?? []
  const evidenceRuns: TestEvidenceRun[] = group.evidence_runs ?? []
  const activeRun: TestEvidenceRun | null =
    evidenceRuns.find((r) => r.run_id === selectedRunId) ?? evidenceRuns[0] ?? null

  const isPassingState = group.status === 'passing' || group.status === 'closed'
  const isDeactivatedState = group.status === 'deactivated'
  const isPendingState = !isPassingState && !isDeactivatedState && group.phase === 'transient'
  const plainDescription =
    group.finding_type?.description ||
    group.logic?.check?.description ||
    group.logic?.summary ||
    (group.what_happened ?? [group.summary ?? '']).join(' ')

  const ruleDefinedIn = group.finding_type?.defined_in ?? group.logic?.check?.defined_in ?? null
  const ruleUsedBy = group.finding_type?.used_by ?? group.logic?.check?.reported_by ?? []
  const ruleUpdated = group.finding_type?.updated ?? group.logic?.check?.updated ?? ''
  const ruleTypeId = group.finding_type?.id ?? group.logic?.check?.type_id ?? group.type_id ?? group.kind
  const slaPolicy = group.logic?.sla_policy
  const isLeaverScenario =
    group.lifecycle === 'leaver' ||
    slaPolicy?.scenario === 'leaver' ||
    (group.lifecycles?.length === 1 && group.lifecycles[0] === 'leaver')
  const effectiveGraceMinutes =
    slaPolicy?.effective_minutes ??
    (isLeaverScenario ? slaPolicy?.leaver_minutes : slaPolicy?.active_minutes) ??
    group.sla_minutes ??
    null
  const gracePolicyKey =
    slaPolicy?.grace_policy_key ?? (isLeaverScenario ? 'leaver' : group.app || 'active')
  const showGraceHeader = group.issue === 'break' && Boolean(slaPolicy) && !slaPolicy?.zero_sla
  const graceFromId = group.display_id || group.id
  const graceHref = `${buildPath(null, 'grace-periods')}?focus=${encodeURIComponent(gracePolicyKey)}&from=${encodeURIComponent(graceFromId)}`
  const attentionCount = affectedMembers.length || scopeMembers.length
  const hasFixGuidance =
    !isDeactivatedState &&
    (!isPassingState || (group.fix ?? []).length > 0 || (group.remedy?.steps ?? []).length > 0)

  const runRetest = () => {
    setRetesting(true)
    const retestOpts = group.app && group.app !== 'core' ? { app: group.app } : undefined
    void api
      .reconcile('full', retestOpts)
      .then(() => {
        onNotify('ok', 'Retest complete.')
        setReload((n) => n + 1)
        onMutated()
      })
      .catch((err: unknown) => onNotify('error', errorMessage(err)))
      .finally(() => setRetesting(false))
  }

  const ruleFixSteps =
    group.finding_type?.fix && group.finding_type.fix.length > 0
      ? group.finding_type.fix
      : Array.isArray(group.logic?.check?.fix)
        ? group.logic!.check!.fix
        : group.fix ?? []

  return (
    <div className="rcp">
      {crumb}

      <header className="rcp-head">
        <div className="rcp-title-row">
          <div className="rcp-title-block">
            <h1 className="rcp-title">{groupTitle(group)}</h1>
            {plainDescription && <p className="rcp-subtitle">{plainDescription}</p>}
          </div>

          <div className="rcp-actions">
            {canWrite && actions.includes('acknowledge') && (
              <button type="button" className="btn" onClick={() => setDialog('acknowledge')}>
                Acknowledge
              </button>
            )}
            {canWrite && actions.includes('assign') && (
              <button type="button" className="btn" onClick={() => setDialog('assign')}>
                Assign
              </button>
            )}
            {canManageTests && group.can_toggle && group.type_id && (
              <button
                type="button"
                className="btn"
                disabled={toggling}
                onClick={() => {
                  const next = !(group.enabled ?? group.status !== 'deactivated')
                  setToggling(true)
                  void api
                    .setCheckEnabled(group.type_id!, next)
                    .then(() => {
                      onNotify(
                        'ok',
                        next
                          ? `Activated ${groupTitle(group)}. Runs on the next sync.`
                          : `Deactivated ${groupTitle(group)}. Open issues close on the next sync.`,
                      )
                      setReload((n) => n + 1)
                      onMutated()
                    })
                    .catch((err: unknown) => onNotify('error', errorMessage(err)))
                    .finally(() => setToggling(false))
                }}
              >
                {(group.enabled ?? group.status !== 'deactivated') ? 'Deactivate' : 'Activate'}
              </button>
            )}
            {more.length > 0 && (
              <Menu>
                <MenuTrigger className="btn">More ▾</MenuTrigger>
                <MenuContent className="menu-popup" align="end">
                  {more.map((item) => (
                    <MenuItem key={item.key} className="menu-item" onSelect={item.run}>
                      {item.text}
                    </MenuItem>
                  ))}
                </MenuContent>
              </Menu>
            )}
          </div>
        </div>

        <div className="rcp-meta">
          <TestStatusPill
            phase={group.phase}
            status={group.status}
            overdueMinutes={group.overdue_minutes}
          />
          {group.status !== 'open' && group.status !== 'passing' && group.status !== 'deactivated' && (
            <StatusChip kind="status" value={group.status} />
          )}

          <span
            className="rcp-fact"
            title={group.last_synced_at ? `Last synced ${formatDateTime(group.last_synced_at)}` : 'Not synced yet'}
          >
            <span className="muted">
              {group.last_synced_at ? `Last synced ${formatRelative(group.last_synced_at)}` : 'Not synced yet'}
            </span>
            <button
              type="button"
              className="inline-retest-btn"
              aria-label="Retest now"
              disabled={!canRetest || retesting}
              title={!canRetest ? 'Requires reconcile:run permission' : retesting ? 'Retesting…' : 'Retest now'}
              onClick={runRetest}
            >
              ↻
            </button>
          </span>

          {!isSyntheticTest && (
            <span className="rcp-fact">
              {owner ? (
                <>
                  <span className="owner-avatar" aria-hidden="true">
                    {initials(owner)}
                  </span>
                  <span>{owner}</span>
                </>
              ) : canWrite && actions.includes('assign') ? (
                <>
                  <span className="muted">Owner:</span>{' '}
                  <button type="button" className="link-btn" onClick={() => setDialog('assign')}>
                    Unassigned (Assign)
                  </button>
                </>
              ) : (
                <span className="muted">Owner: Unassigned</span>
              )}
            </span>
          )}

          <span className="rcp-fact tool-cell">
            <ToolIcon tool={toolForApp(group.app)} size={15} />
            <span>{appName(group.app)}</span>
          </span>

          {showGraceHeader && (
            <span className="rcp-fact">
              <span className="muted">Grace period:</span>
              {onOpenGracePeriods ? (
                <a
                  href={graceHref}
                  className="link-btn"
                  title="Open Grace Period Settings"
                  onClick={inApp(() => onOpenGracePeriods(gracePolicyKey, graceFromId))}
                >
                  {formatGraceDuration(effectiveGraceMinutes)}
                </a>
              ) : (
                <span>{formatGraceDuration(effectiveGraceMinutes)}</span>
              )}
            </span>
          )}

          {!isSyntheticTest && (links.length > 0 || canWrite) && (
            <span className="rcp-fact rcp-tickets">
              <span className="muted">Tickets:</span>
              {links.map((link) => {
                const href = safeHttpUrl(link.url)
                return (
                  <span key={link.id} className="rcp-ticket">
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
                        className="rcp-ticket-rm"
                        aria-label={`Remove link ${link.label}`}
                        onClick={() =>
                          void api
                            .removeRootCauseLink(group.id, link.id)
                            .then(() => {
                              onNotify('ok', `Removed link ${link.label}`)
                              setReload((n) => n + 1)
                            })
                            .catch((err) => onNotify('error', errorMessage(err)))
                        }
                      >
                        ×
                      </button>
                    )}
                  </span>
                )
              })}
              {canWrite && (
                <button type="button" className="link-btn" onClick={() => setLinking(true)}>
                  {links.length === 0 ? '+ Add link' : '+ Add'}
                </button>
              )}
            </span>
          )}
        </div>
      </header>

      <Tabs
        value={section}
        onValueChange={(next) => {
          if (next) setSection(next as SectionTab)
        }}
      >
        <TabsList className="tabbar" aria-label="Test sections">
          <TabsTab value="results" className="tabbar-item">
            Results <span className="tabbar-c">{totalResultsCount || scopeMembers.length}</span>
          </TabsTab>
          <TabsTab value="evidence" className="tabbar-item">
            Evidence {evidenceRuns.length > 0 && <span className="tabbar-c">{evidenceRuns.length}</span>}
          </TabsTab>
          <TabsTab value="history" className="tabbar-item">
            History
          </TabsTab>
        </TabsList>

        <TabsPanel value="results" className="rcp-panel">
          {isDeactivatedState && (
            <section className="card rcp-card rcp-calm-off" aria-labelledby="rcp-status-head">
              <h2 className="rcp-label" id="rcp-status-head">
                Deactivated
              </h2>
              <p className="rcp-summary">
                This test is deactivated and does not run during sync. {plainDescription}
              </p>
            </section>
          )}

          <section className="card rcp-people" aria-labelledby="rcp-people">
            {!isDeactivatedState && (
              <div className="results-attn-head">
                <span className="results-attn-title">
                  {isPassingState ? (
                    <>
                      <StatusPill tone="ok" label="Passing" />
                      <span>
                        {totalResultsCount > 0
                          ? `All ${totalResultsCount} evaluated ${totalResultsCount === 1 ? 'item passes' : 'items pass'}`
                          : 'All evaluated items pass'}
                      </span>
                    </>
                  ) : isPendingState ? (
                    <>
                      <StatusPill tone="warn" label="Pending" />
                      <span>
                        {plural(pendingMembers.length || attentionCount, 'item')} within grace window
                      </span>
                    </>
                  ) : (
                    <>
                      <svg
                        className="attn-icon"
                        viewBox="0 0 20 20"
                        width="18"
                        height="18"
                        aria-hidden="true"
                      >
                        <path d="M10 1.8 18.2 10 10 18.2 1.8 10 10 1.8Z" fill="currentColor" />
                        <path
                          d="M10 6.2v4.6M10 13.6h.01"
                          stroke="var(--panel)"
                          strokeWidth="2"
                          strokeLinecap="round"
                        />
                      </svg>
                      <span>
                        {plural(attentionCount, 'item')} {attentionCount === 1 ? 'needs' : 'need'} attention
                      </span>
                    </>
                  )}
                </span>
                {hasFixGuidance && (
                  <button
                    type="button"
                    className="btn primary"
                    onClick={() => setFixOpen(true)}
                  >
                    <span>How to fix</span>
                    <span aria-hidden="true">⇥</span>
                  </button>
                )}
              </div>
            )}

            <div className="rcp-people-head">
              <h2 id="rcp-people">
                {group.kind === 'unmanaged_account'
                  ? 'Accounts'
                  : totalResultsCount === 0 && scopeMembers.length > 0
                    ? 'Inspected resources'
                    : 'Evaluated users'}{' '}
                · {totalResultsCount || scopeMembers.length}
              </h2>

              {totalResultsCount > 0 && (
                <div className="rcp-people-controls">
                  <SegmentedControl
                    aria-label="Result filter"
                    className="seg"
                    value={resultFilter}
                    onValueChange={(next) => {
                      if (next) {
                        setResultFilter(next as ResultFilter)
                        setMemberLimit(50)
                      }
                    }}
                  >
                    <SegmentedControlIndicator className="seg-indicator" />
                    <SegmentedControlItem value="all" className="seg-item">
                      All · {totalResultsCount}
                    </SegmentedControlItem>
                    <SegmentedControlItem value="failing" className="seg-item">
                      Failing · {failingMembers.length}
                    </SegmentedControlItem>
                    {pendingMembers.length > 0 && (
                      <SegmentedControlItem value="pending" className="seg-item">
                        Pending · {pendingMembers.length}
                      </SegmentedControlItem>
                    )}
                    <SegmentedControlItem value="passing" className="seg-item">
                      Passing · {passingCount}
                    </SegmentedControlItem>
                  </SegmentedControl>

                  <InputGroup className="field search-field rcp-search">
                    <span aria-hidden="true">⌕</span>
                    <Input
                      type="search"
                      placeholder="Filter users or resources…"
                      aria-label="Filter evaluated users"
                      value={memberQuery}
                      onValueChange={(val) => {
                        setMemberQuery(val)
                        setMemberLimit(50)
                        if (!val.trim() && person) onClearPerson?.()
                      }}
                    />
                    <InputClear className="search-clear" aria-label="Clear search">
                      ×
                    </InputClear>
                  </InputGroup>
                </div>
              )}
            </div>

            {totalResultsCount === 0 ? (
              scopeMembers.length > 0 ? (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">Resource</th>
                        <th scope="col">Detail</th>
                        <th scope="col">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {scopeMembers.map((m) => {
                        const resHref = safeHttpUrl(m.resource_url)
                        const resText = m.resource || m.person.name || m.group || '—'
                        const resType = m.resource_type || 'Configuration'
                        const detailText = m.detail || m.hop.name || '—'
                        return (
                          <tr key={m.finding_id}>
                            <td>
                              <div className="cell-title mono-sm">
                                {resHref ? (
                                  <a className="rcp-res-link" href={resHref} target="_blank" rel="noreferrer noopener">
                                    {resText} ↗
                                  </a>
                                ) : (
                                  resText
                                )}
                              </div>
                              {resType && <div className="list-sub">{resType}</div>}
                            </td>
                            <td>{detailText}</td>
                            <td>
                              <TestStatusPill
                                phase={m.pending ? 'transient' : group.phase}
                                status={m.pending ? 'pending' : m.status}
                                overdueMinutes={m.overdue_minutes}
                              />
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty-inline muted">
                  {isPassingState ? 'All evaluated items pass this test.' : 'No users evaluated for this test yet.'}
                </div>
              )
            ) : combinedRows.length === 0 ? (
              <div className="empty-inline muted">
                {resultFilter === 'passing' && passingCount === 0
                  ? 'No passing users for this test.'
                  : resultFilter === 'failing' && failingMembers.length === 0
                    ? 'No overdue failing users for this test.'
                    : resultFilter === 'pending' && pendingMembers.length === 0
                      ? 'No pending users within grace window for this test.'
                      : 'No users match this filter.'}
              </div>
            ) : (
              <>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">{group.kind === 'unmanaged_account' ? 'Account' : 'User'}</th>
                        <th scope="col">Lifecycle</th>
                        <th scope="col">Baseline</th>
                        <th scope="col">Resource</th>
                        <th scope="col">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleRows.map((row) => {
                        if (row.kind === 'failing' || row.kind === 'pending') {
                          const m = row.member
                          const baselineText =
                            m.baseline_id && m.baseline_id !== 'no-baseline' ? baselineName(m.baseline_id) : '—'
                          const resourceLabel = m.resource || m.group || m.detail || m.hop.name
                          const resourceHref = safeHttpUrl(m.resource_url)
                          const resourceType = m.resource_type || m.hop.name || 'Resource'
                          return (
                            <tr key={row.key}>
                              <td>
                                <a
                                  className="rcp-person"
                                  href={subjectHref(subjectKey(m))}
                                  onClick={inApp(() => onOpenGrant(subjectKey(m)))}
                                >
                                  <strong>{m.person.name}</strong>
                                  {m.person.email && <span className="muted">{m.person.email}</span>}
                                </a>
                              </td>
                              <td>{formatLifecycle(m.lifecycle)}</td>
                              <td className="mono-sm">{baselineText}</td>
                              <td>
                                <div className="cell-title mono-sm">
                                  {resourceHref ? (
                                    <a
                                      className="rcp-res-link"
                                      href={resourceHref}
                                      target="_blank"
                                      rel="noreferrer noopener"
                                      title={`Open ${resourceLabel} in ${appName(group.app)}`}
                                    >
                                      {resourceLabel} ↗
                                    </a>
                                  ) : (
                                    resourceLabel
                                  )}
                                </div>
                                <div className="list-sub">{resourceType}</div>
                              </td>
                              <td>
                                <TestStatusPill
                                  phase={m.pending ? 'transient' : 'stuck'}
                                  status={m.pending ? 'pending' : m.status}
                                  overdueMinutes={m.overdue_minutes}
                                />
                              </td>
                            </tr>
                          )
                        }
                        const pm = row.member
                        const passResLabel = pm.resource || pm.group || '—'
                        const passResHref = safeHttpUrl(pm.resource_url)
                        const passResType = pm.resource_type || 'Access grant'
                        return (
                          <tr key={row.key}>
                            <td>
                              <a
                                className="rcp-person"
                                href={subjectHref(pm.grant_id)}
                                onClick={inApp(() => onOpenGrant(pm.grant_id))}
                              >
                                <strong>{pm.person.name}</strong>
                                {pm.person.email && <span className="muted">{pm.person.email}</span>}
                              </a>
                            </td>
                            <td>{formatLifecycle(pm.lifecycle)}</td>
                            <td className="mono-sm">
                              {pm.baseline_id && pm.baseline_id !== 'no-baseline' ? baselineName(pm.baseline_id) : '—'}
                            </td>
                            <td>
                              <div className="cell-title mono-sm">
                                {passResHref ? (
                                  <a
                                    className="rcp-res-link"
                                    href={passResHref}
                                    target="_blank"
                                    rel="noreferrer noopener"
                                    title={`Open ${passResLabel} in ${appName(group.app)}`}
                                  >
                                    {passResLabel} ↗
                                  </a>
                                ) : (
                                  passResLabel
                                )}
                              </div>
                              <div className="list-sub">{passResType}</div>
                            </td>
                            <td>
                              <StatusPill tone="ok" label="Passing" />
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                {combinedRows.length > memberLimit && (
                  <div className="rcp-more-bar">
                    <button type="button" className="btn" onClick={() => setMemberLimit((n) => n + 50)}>
                      Show more ({combinedRows.length - memberLimit} left)
                    </button>
                  </div>
                )}
              </>
            )}
          </section>
        </TabsPanel>

        <TabsPanel value="evidence" className="rcp-panel">
          <section className="card rcp-card" aria-labelledby="rcp-rule-about">
            <h2 className="rcp-label" id="rcp-rule-about">
              Rule logic
            </h2>
            <p className="rcp-summary">{plainDescription || 'Continuous verification rule run on each sync.'}</p>

            <dl className="rcp-rule-facts">
              <div>
                <dt>Kind</dt>
                <dd>{group.issue === 'risk' ? 'Risk test' : 'Access test'}</dd>
              </div>
              <div>
                <dt>Integration</dt>
                <dd>
                  <span className="rcp-inline-tool">
                    <ToolIcon tool={toolForApp(group.app)} size={15} />
                    <span>{appName(group.app)}</span>
                  </span>
                </dd>
              </div>
              {slaPolicy && (slaPolicy.zero_sla || (slaPolicy.floor_minutes != null && slaPolicy.floor_minutes > 0)) && (
                <div>
                  <dt>Minimum floor</dt>
                  <dd>
                    {slaPolicy.zero_sla
                      ? '0 min (immediate check)'
                      : `${slaPolicy.floor_minutes} min (${appName(group.app)} floor)`}
                  </dd>
                </div>
              )}
              {slaPolicy && !slaPolicy.zero_sla && (
                <div>
                  <dt>Grace period</dt>
                  <dd>{formatGraceDuration(effectiveGraceMinutes)}</dd>
                </div>
              )}
              {ruleDefinedIn && (
                <div>
                  <dt>Defined in</dt>
                  <dd>{ruleDefinedIn === 'core' ? 'Muster (core catalog)' : `${ruleDefinedIn} integration`}</dd>
                </div>
              )}
              {ruleUsedBy.length > 0 && (
                <div>
                  <dt>Reported by</dt>
                  <dd>{ruleUsedBy.join(', ')}</dd>
                </div>
              )}
              {ruleUpdated && (
                <div>
                  <dt>Definition updated</dt>
                  <dd>{ruleUpdated}</dd>
                </div>
              )}
              <div>
                <dt>Test ID</dt>
                <dd>
                  <code>{group.display_id ?? ruleTypeId}</code>
                </dd>
              </div>
            </dl>

            <div className="rcp-rule-code-wrap">
              {group.logic?.kind === 'access' ? (
                (group.logic.baselines ?? []).length > 0 ? (
                  <div className="rcp-ev-logic">
                    <p className="card-sub">{group.logic.summary}</p>
                    <pre className="logic-code">
                      {(group.logic.baselines ?? [])
                        .map(
                          (b) =>
                            `baseline ${b.id}:\n  when: ${b.when}\n  access:\n${b.grants
                              .map(
                                (g) =>
                                  `    - app: ${g.app}${g.group ? `, group: ${g.group}` : ''}${g.role ? `, role: ${g.role}` : ''}${g.binding ? `, binding: ${g.binding}` : ''}${g.scope ? `, scope: ${g.scope}` : ''}`,
                              )
                              .join('\n')}`,
                        )
                        .join('\n\n')}
                    </pre>
                  </div>
                ) : (
                  <p className="muted">No active baseline rules target {appName(group.app)} yet.</p>
                )
              ) : ruleFixSteps.length > 0 ? (
                <div className="rcp-ev-logic">
                  <p className="card-sub">Remediation logic when this risk test flags an item:</p>
                  <ol className="rcp-rule-steps">
                    {ruleFixSteps.map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </div>
              ) : null}
            </div>
          </section>

          <section className="card rcp-people" aria-labelledby="rcp-runs-head">
            <div className="rcp-people-head">
              <div>
                <h2 id="rcp-runs-head">Run evidence · {evidenceRuns.length}</h2>
                <span className="card-sub">
                  One row per test run. Select any past run row to inspect the exact evidence captured on that run.
                </span>
              </div>
            </div>

            {evidenceRuns.length === 0 ? (
              <div className="empty-inline muted">No test runs recorded yet.</div>
            ) : (
              <>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">Run time</th>
                        <th scope="col">Cadence</th>
                        <th scope="col">Result</th>
                        <th scope="col">Evaluated</th>
                        <th scope="col">Summary</th>
                      </tr>
                    </thead>
                    <tbody>
                      {evidenceRuns.map((run) => {
                        const isSelected = activeRun?.run_id === run.run_id
                        return (
                          <tr
                            key={run.run_id}
                            className={isSelected ? 'clickable-row rcp-run-selected' : 'clickable-row'}
                            tabIndex={0}
                            aria-selected={isSelected}
                            onClick={() => setSelectedRunId(run.run_id)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                setSelectedRunId(run.run_id)
                              }
                            }}
                          >
                            <td>
                              <strong>{formatDateTime(run.ran_at)}</strong>
                              <div className="list-sub mono">{run.run_id}</div>
                            </td>
                            <td>
                              <span className="tag">{run.scope}</span>
                            </td>
                            <td>
                              <TestStatusPill status={run.status} />
                            </td>
                            <td className="mono-sm">{run.evaluated_count}</td>
                            <td>{run.summary}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>

                {activeRun && (
                  <div className="rcp-run-detail" role="region" aria-label={`Evidence for ${activeRun.run_id}`}>
                    <div className="rcp-run-detail-head">
                      <div>
                        <div className="rcp-label">Selected run evidence</div>
                        <h3 className="rcp-section-title">
                          {formatDateTime(activeRun.ran_at)} <span className="muted mono-sm">({activeRun.run_id})</span>
                        </h3>
                      </div>
                      <TestStatusPill status={activeRun.status} />
                    </div>

                    {activeRun.observations.length === 0 && activeRun.audit_events.length === 0 ? (
                      <p className="muted">No raw anomalies or audit events recorded on this run.</p>
                    ) : (
                      <div className="rcp-run-items">
                        {activeRun.observations.map((obs, idx) => (
                          <div key={`${activeRun.run_id}-obs-${idx}`} className="rcp-run-obs">
                            <div className="rcp-run-obs-top">
                              <strong>{obs.step_name || 'Verification read'}</strong>
                              {obs.resource &&
                                (safeHttpUrl(obs.resource_url) ? (
                                  <a
                                    className="tag mono rcp-res-link"
                                    href={safeHttpUrl(obs.resource_url)!}
                                    target="_blank"
                                    rel="noreferrer noopener"
                                  >
                                    {obs.resource} ↗
                                  </a>
                                ) : (
                                  <span className="tag mono">{obs.resource}</span>
                                ))}
                              {obs.resource_type && <span className="muted">{obs.resource_type}</span>}
                              {obs.baseline_id && (
                                <span className="muted mono-sm">Baseline: {baselineName(obs.baseline_id)}</span>
                              )}
                            </div>
                            {obs.detail && (
                              <p className="rcp-proof-line">
                                {obs.detail}
                                {obs.note ? ` ${obs.note}` : ''}
                              </p>
                            )}
                            {obs.evidence && <p className="rcp-proof-line mono-sm">Read: {obs.evidence}</p>}
                            {obs.raw && <RawResponse raw={obs.raw} label="Show raw response" />}
                          </div>
                        ))}

                        {activeRun.audit_events.map((ev, idx) => (
                          <div key={`${activeRun.run_id}-ev-${idx}`} className="rcp-run-obs">
                            <div className="rcp-run-obs-top">
                              <strong>Correlated vendor event</strong>
                              <span className="muted">Correlation by time and target, not proof</span>
                            </div>
                            <p className="rcp-proof-line">
                              {ev.summary || ev.action} · by {ev.actor || 'unknown actor'} ·{' '}
                              {formatDateTime(ev.occurred_at)}
                              {ev.synthetic ? ' · demo data' : ''}
                            </p>
                            {ev.raw && <RawResponse raw={ev.raw} label="Show raw event" />}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </section>
        </TabsPanel>

        <TabsPanel value="history" className="rcp-panel">
          {(() => {
            const histDays = group.sla_history?.days ?? []
            const histSummary = group.sla_history?.summary ?? {
              monitored_days: 0,
              met_days: 0,
              missed_days: 0,
              unmonitored_days: 0,
            }
            return (
              <section className="card rcp-card" aria-labelledby="rcp-hist-head">
                <div className="rcp-hist-top">
                  <div>
                    <h2 className="rcp-section-title" id="rcp-hist-head">
                      Daily compliance (last 30 days)
                    </h2>
                    <p className="card-sub">
                      Green for monitored days with zero breaches, red for overdue breaches, gray for unmonitored days.
                    </p>
                  </div>
                  <div className="hist-legend">
                    <span>
                      <strong className="ok-text">{plural(histSummary.met_days, 'day')} on time</strong>
                    </span>
                    {histSummary.missed_days > 0 && (
                      <span>
                        <strong className="bad-text">{plural(histSummary.missed_days, 'day')} overdue</strong>
                      </span>
                    )}
                    {histSummary.unmonitored_days > 0 && (
                      <span className="muted">{plural(histSummary.unmonitored_days, 'day')} unmonitored</span>
                    )}
                  </div>
                </div>

                {histDays.length > 0 ? (
                  <div
                    className="hist-strip"
                    role="img"
                    aria-label={`${histSummary.met_days} days on time, ${histSummary.missed_days} days overdue, ${histSummary.unmonitored_days} days unmonitored`}
                  >
                    {histDays.map((d) => (
                      <div
                        key={d.date}
                        className={`hist-day${d.status === 'missed' ? ' miss' : d.status === 'unmonitored' ? ' unmonitored' : ''}`}
                        title={`${d.date}: ${d.status === 'met' ? 'On time' : d.status === 'missed' ? 'Overdue' : 'Unmonitored'}`}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="empty-inline muted">No history recorded yet.</div>
                )}

                <p className="card-sub rcp-hist-meta">
                  {group.first_seen ? `First seen ${formatDateTime(group.first_seen)} · ` : ''}
                  {plural(affectedMembers.length || scopeMembers.length, 'open result', 'open results')}.
                </p>

                {affectedMembers.length > 0 ? (
                  <div className="table-wrap rcp-hist-table">
                    <table className="table">
                      <thead>
                        <tr>
                          <th scope="col">User</th>
                          <th scope="col">Lifecycle</th>
                          <th scope="col">Baseline</th>
                          <th scope="col">Outcome</th>
                        </tr>
                      </thead>
                      <tbody>
                        {affectedMembers.map((m) => {
                          const met = m.sla_met != null ? m.sla_met : Boolean(m.pending)
                          return (
                            <tr key={m.finding_id}>
                              <td>
                                <strong>{m.person.name}</strong>
                              </td>
                              <td>{formatLifecycle(m.lifecycle)}</td>
                              <td className="mono-sm">
                                {m.baseline_id && m.baseline_id !== 'no-baseline' ? baselineName(m.baseline_id) : '—'}
                              </td>
                              <td>
                                <StatusPill tone={met ? 'ok' : 'bad'} label={met ? 'On time' : 'Overdue'} />
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  scopeMembers.length > 0 && (
                    <div className="table-wrap rcp-hist-table">
                      <table className="table">
                        <thead>
                          <tr>
                            <th scope="col">Resource</th>
                            <th scope="col">Outcome</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scopeMembers.map((m) => (
                            <tr key={m.finding_id}>
                              <td>
                                <div className="cell-title mono-sm">{m.resource || m.person.name || '—'}</div>
                                {m.resource_type && <div className="list-sub">{m.resource_type}</div>}
                              </td>
                              <td>
                                <StatusPill tone="bad" label="Overdue" />
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )
                )}
              </section>
            )
          })()}
        </TabsPanel>
      </Tabs>

      <HowToFixDrawer
        open={fixOpen}
        group={group}
        attentionCount={attentionCount}
        isLeaverScenario={isLeaverScenario}
        effectiveGraceMinutes={effectiveGraceMinutes}
        canEditSpec={canEditSpec}
        canRetest={canRetest}
        retesting={retesting}
        onClose={() => setFixOpen(false)}
        onRetest={runRetest}
        onAddToBaseline={
          canEditSpec && group.members.length > 0
            ? () => {
                setFixOpen(false)
                setAddToBaseline(true)
              }
            : undefined
        }
      />

      {dialog && (
        <ActionDialog
          kind={dialog}
          target="issue"
          subject={groupTitle(group)}
          scopeNote={`This applies to the ${plural(group.blast_radius.affected, 'finding')} in this test. A user who enters this state later starts as open.`}
          initialAssignee={group.assignees.length === 1 ? group.assignees[0] : ''}
          onClose={() => setDialog(null)}
          onSubmit={(values) => perform(dialog, values)}
        />
      )}
      {linking && (
        <LinkDialog
          onClose={() => setLinking(false)}
          onError={(text) => onNotify('error', text)}
          onSave={async (url, linkLabel) => {
            await api.addRootCauseLink(group.id, { url, label: linkLabel })
            onNotify('ok', 'Added link.')
            setLinking(false)
            setReload((n) => n + 1)
          }}
        />
      )}
      {addToBaseline && group.members[0] && (
        <AddToBaselineDialog
          findingId={group.members[0].finding_id}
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
      {waiverOpen &&
        waiverSlot &&
        waiverSlot({
          scope: 'root_cause',
          targetId: group.id,
          subject: groupTitle(group),
          count: group.blast_radius.affected,
          onClose: () => setWaiverOpen(false),
          onDone: (text: string) => {
            setWaiverOpen(false)
            onNotify('ok', text)
            setReload((n) => n + 1)
            onMutated()
          },
          onError: (text: string) => onNotify('error', text),
        })}
    </div>
  )
}
