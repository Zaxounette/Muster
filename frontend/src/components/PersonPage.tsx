import { useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@ui-sdk/react/tabs'
import { api, errorMessage } from '../api'
import { formatDateTime, formatRelative } from '../format'
import { idpName, theIdp } from '../idp'
import { label } from '../labels'
import { buildPath, inApp } from '../router'
import { accountTool, accountToolName } from '../tools'
import type { PersonDetail, PersonEntry, PersonFilter, PersonTool } from '../types'
import { ErrorBox } from './ErrorBox'
import { StatusPill, type StatusTone } from './StatusPill'
import { ToolIcon } from './ToolIcon'

type PersonTab = 'access' | 'attributes' | 'accounts'

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/

function attributeLabel(name: string): string {
  if (/\s/.test(name)) return name
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim().toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function normGroupKey(name: string): string {
  const cleaned = name.trim().toLowerCase().replace(/^@/, '')
  const at = cleaned.indexOf('@')
  return at >= 0 ? cleaned.slice(0, at) : cleaned
}

function defaultGroupResourceType(app: string): string {
  if (app === 'idp') return 'Directory group'
  if (app === 'workspace') return 'Workspace group'
  if (app === 'slack') return 'User group'
  if (app === 'github') return 'GitHub team'
  return 'Group membership'
}

function isUnmanagedPerson(p: Pick<PersonEntry, 'flags' | 'idp_status'>): boolean {
  return p.flags.includes('not_in_idp') || p.idp_status === null
}

function headerStatusBadge(p: PersonDetail): { label: string; tone: StatusTone } {
  if (isUnmanagedPerson(p)) {
    return { label: `Not in ${idpName() || 'IdP'}`, tone: 'warn' }
  }
  if (p.lifecycle === 'leaver') {
    return p.findings.open > 0
      ? { label: 'Offboarding', tone: 'warn' }
      : { label: 'Offboarded', tone: 'neutral' }
  }
  const st = (p.idp_status ?? '').toUpperCase()
  if (st === 'SUSPENDED' || st === 'ON_LEAVE') {
    return { label: 'On leave', tone: 'neutral' }
  }
  if (st === 'STAGED' || st === 'PROVISIONED' || st === 'UPCOMING') {
    return { label: 'Upcoming', tone: 'neutral' }
  }
  return { label: 'Active', tone: 'ok' }
}

function accountSignIn(tool: PersonTool): string | null {
  for (const attr of tool.attributes) {
    const key = attr.name.toLowerCase().replace(/[^a-z0-9]/g, '')
    if (key === 'lastsignin' || key === 'lastlogin' || key === 'lastlogintime') {
      return attr.value
    }
  }
  return null
}

interface ResourceRow {
  id: string
  name: string
  accountHint: string | null
  resourceType: string
  grantedBy: string
  statusKind: 'failing' | 'pending' | 'passing'
  statusLabel: string
  statusTone: StatusTone
  testId: string
}

interface ToolGroup {
  app: string
  source: string
  name: string
  accounts: PersonTool[]
  rows: ResourceRow[]
  unreadableGroups: boolean
  failingCount: number
  pendingCount: number
  rollupLabel: string
  rollupTone: StatusTone
}

function buildToolGroups(detail: PersonDetail): ToolGroup[] {
  const byApp = new Map<string, PersonTool[]>()
  for (const t of detail.tools) {
    const list = byApp.get(t.app) ?? []
    list.push(t)
    byApp.set(t.app, list)
  }
  for (const a of detail.access) {
    if (!byApp.has(a.app)) byApp.set(a.app, [])
  }
  for (const r of detail.risks) {
    if (!byApp.has(r.app)) byApp.set(r.app, [])
  }

  const baselineGroups = detail.baseline_groups ?? {}
  const groups: ToolGroup[] = []

  for (const [app, accounts] of byApp.entries()) {
    const firstSource = accounts[0]?.source ?? ''
    const displayName = accountToolName(app, firstSource)
    const rows: ResourceRow[] = []
    const coveredGroupKeys = new Set<string>()

    // 1. Baseline-governed / lifecycle / unmanaged Grant rows
    for (const a of detail.access) {
      if (a.app !== app) continue
      const isPassing = a.result === 'conformant'
      const isPending = !isPassing && a.phase === 'transient'
      const statusKind: ResourceRow['statusKind'] = isPassing ? 'passing' : isPending ? 'pending' : 'failing'
      const statusLabel = isPassing ? 'Passing' : isPending ? 'Pending' : 'Failing'
      const statusTone: StatusTone = isPassing ? 'ok' : isPending ? 'warn' : 'bad'
      const name = a.resource || (a.group === 'account' ? `${displayName} account` : a.group)
      if (a.group && a.group !== 'account') {
        coveredGroupKeys.add(normGroupKey(a.group))
      }
      rows.push({
        id: `grant:${a.grant_id}`,
        name,
        accountHint: null,
        resourceType: a.resource_type || (a.group === 'account' ? `${displayName} account` : defaultGroupResourceType(app)),
        grantedBy: a.baseline_id ? a.baseline_id : 'No baseline',
        statusKind,
        statusLabel,
        statusTone,
        testId: a.test_id || a.issue_id || `access:${a.lifecycle === 'leaver' ? 'leaver' : 'active'}:${app}`,
      })
    }

    // 2. Open Risk rows (including ungoverned_group_membership, duplicate accounts, admin roles, delegates, sheets, etc.)
    for (const r of detail.risks) {
      if (r.app !== app) continue
      const isUngoverned = r.type_id === 'ungoverned_group_membership'
      const name = r.resource || r.label
      if (isUngoverned && name) {
        coveredGroupKeys.add(normGroupKey(name))
      }
      rows.push({
        id: `risk:${r.finding_id}`,
        name,
        accountHint: null,
        resourceType: r.resource_type || (isUngoverned ? defaultGroupResourceType(app) : 'Policy check'),
        grantedBy: isUngoverned ? 'No baseline' : r.step || 'Policy check',
        statusKind: 'failing',
        statusLabel: 'Failing',
        statusTone: 'bad',
        testId: r.test_id || r.issue_id || `type:${r.type_id || 'config'}:${app}`,
      })
    }

    // 3. Observed directory groups not already represented by a Grant or Risk row
    const multiAccount = accounts.length > 1
    for (const acct of accounts) {
      if (acct.groups === null) continue
      for (const grp of acct.groups) {
        const clean = grp.trim()
        if (!clean) continue
        const norm = normGroupKey(clean)
        if (coveredGroupKeys.has(norm)) continue
        coveredGroupKeys.add(norm)
        const matchedBaseline =
          baselineGroups[`${app}:${norm}`] ?? (app === 'idp' ? baselineGroups[`idp:${norm}`] : undefined)
        if (matchedBaseline) {
          rows.push({
            id: `obs:${app}:${acct.external_id}:${clean}`,
            name: clean,
            accountHint: multiAccount ? acct.external_id : null,
            resourceType: defaultGroupResourceType(app),
            grantedBy: matchedBaseline,
            statusKind: 'passing',
            statusLabel: 'Passing',
            statusTone: 'ok',
            testId: `access:${detail.lifecycle === 'leaver' ? 'leaver' : 'active'}:${app}`,
          })
        } else {
          rows.push({
            id: `obs:${app}:${acct.external_id}:${clean}`,
            name: clean,
            accountHint: multiAccount ? acct.external_id : null,
            resourceType: defaultGroupResourceType(app),
            grantedBy: 'No baseline',
            statusKind: 'failing',
            statusLabel: 'Failing',
            statusTone: 'bad',
            testId: `type:ungoverned_group_membership:${app}`,
          })
        }
      }
    }

    rows.sort((a, b) => {
      const rank = (k: ResourceRow['statusKind']) => (k === 'failing' ? 0 : k === 'pending' ? 1 : 2)
      return rank(a.statusKind) - rank(b.statusKind) || a.name.localeCompare(b.name)
    })

    const unreadableGroups =
      accounts.length > 0 && accounts.every((acct) => acct.groups === null) && rows.length === 0

    const failingCount = rows.filter((r) => r.statusKind === 'failing').length
    const pendingCount = rows.filter((r) => r.statusKind === 'pending').length
    let rollupLabel = 'Passing'
    let rollupTone: StatusTone = 'ok'
    if (failingCount > 0) {
      rollupLabel = `${failingCount} Failing`
      rollupTone = 'bad'
    } else if (pendingCount > 0) {
      rollupLabel = `${pendingCount} Pending`
      rollupTone = 'warn'
    } else if (unreadableGroups) {
      rollupLabel = 'Not read'
      rollupTone = 'neutral'
    }

    groups.push({
      app,
      source: firstSource,
      name: displayName,
      accounts,
      rows,
      unreadableGroups,
      failingCount,
      pendingCount,
      rollupLabel,
      rollupTone,
    })
  }

  groups.sort((a, b) => {
    if (a.app === 'idp' && b.app !== 'idp') return -1
    if (b.app === 'idp' && a.app !== 'idp') return 1
    if (a.failingCount !== b.failingCount) return b.failingCount - a.failingCount
    if (a.pendingCount !== b.pendingCount) return b.pendingCount - a.pendingCount
    return a.name.localeCompare(b.name)
  })

  return groups
}

interface AttributeEntry {
  key: string
  app: string
  source: string
  toolName: string
  name: string
  value: string
}

function buildAttributes(detail: PersonDetail): AttributeEntry[] {
  const out: AttributeEntry[] = []
  for (const tool of detail.tools) {
    const tName = accountToolName(tool.app, tool.source)
    for (const attr of tool.attributes) {
      if (!attr.name || !attr.value) continue
      out.push({
        key: `${tool.app}:${tool.external_id}:${attr.name}`,
        app: tool.app,
        source: tool.source,
        toolName: tName,
        name: attributeLabel(attr.name),
        value: ISO_TIME.test(attr.value) ? formatDateTime(attr.value) : attr.value,
      })
    }
  }
  return out
}

interface PersonPageProps {
  personId: string
  initialPerson?: PersonEntry | null
  version: number
  onBack: () => void
  onOpenTest: (testId: string, person: PersonFilter) => void
}

export function PersonPage({
  personId,
  initialPerson,
  version,
  onBack,
  onOpenTest,
}: PersonPageProps) {
  const [detail, setDetail] = useState<PersonDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [tab, setTab] = useState<PersonTab>('access')
  const [openTools, setOpenTools] = useState<Record<string, boolean>>({})
  const [attrTool, setAttrTool] = useState<string>('all')
  const [attrQuery, setAttrQuery] = useState<string>('')

  useEffect(() => {
    let cancelled = false
    api
      .personDetailById(personId)
      .then((body) => {
        if (cancelled) return
        setDetail(body)
        setError(null)
        const groups = buildToolGroups(body)
        const initialOpen: Record<string, boolean> = {}
        for (const g of groups) {
          initialOpen[g.app] = g.failingCount > 0 || g.pendingCount > 0
        }
        setOpenTools(initialOpen)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [personId, version, reload])

  const toolGroups = useMemo(() => (detail ? buildToolGroups(detail) : []), [detail])
  const allAttributes = useMemo(() => (detail ? buildAttributes(detail) : []), [detail])

  const attrToolOptions = useMemo(() => {
    const seen = new Map<string, string>()
    for (const a of allAttributes) {
      if (!seen.has(a.app)) seen.set(a.app, a.toolName)
    }
    return [['all', 'All'] as const, ...[...seen.entries()]]
  }, [allAttributes])

  const filteredAttributes = useMemo(() => {
    const needle = attrQuery.trim().toLowerCase()
    return allAttributes.filter((a) => {
      if (attrTool !== 'all' && a.app !== attrTool) return false
      if (!needle) return true
      return `${a.name} ${a.value} ${a.toolName}`.toLowerCase().includes(needle)
    })
  }, [allAttributes, attrTool, attrQuery])

  const listHref = buildPath(null, 'people')
  const displayName = detail?.name ?? initialPerson?.name ?? 'User'

  const crumb = (
    <nav className="rcp-crumb" aria-label="Breadcrumb">
      <a href={listHref} onClick={inApp(onBack)}>
        Users
      </a>
      <span aria-hidden="true">/</span>
      <span aria-current="page">{displayName}</span>
    </nav>
  )

  if (error) {
    return (
      <div className="rcp person-page">
        {crumb}
        <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
      </div>
    )
  }

  if (!detail) {
    return (
      <div className="rcp person-page">
        {crumb}
        <div className="panel-state">Loading user profile…</div>
      </div>
    )
  }

  const statusBadge = headerStatusBadge(detail)
  const profileAttrs = detail.profile?.attributes ?? {}
  const headerFacts = [
    detail.department || profileAttrs.department,
    detail.title || profileAttrs.title,
    profileAttrs.location,
    profileAttrs.workerType,
  ].filter((v): v is string => Boolean(v && v.trim()))

  const standingPrivs = detail.profile?.standing_privileges ?? []
  const uniqueTools: { app: string; source: string }[] = []
  const seenToolKeys = new Set<string>()
  for (const t of detail.tools) {
    const k = accountTool(t.app, t.source)
    if (!seenToolKeys.has(k)) {
      seenToolKeys.add(k)
      uniqueTools.push({ app: t.app, source: t.source })
    }
  }

  const totalResourceRows = toolGroups.reduce((sum, g) => sum + g.rows.length, 0)
  const personFilterObj: PersonFilter = {
    id: detail.person_id ?? personId,
    name: detail.name,
    email: detail.email,
    notInIdp: isUnmanagedPerson(detail),
  }

  const linkedPrivByKey = new Map<string, string | null>()
  for (const la of detail.profile?.linked_apps ?? []) {
    linkedPrivByKey.set(`${la.app}:${la.external_id}`, la.privilege)
  }

  const toggleTool = (app: string) => {
    setOpenTools((prev) => ({ ...prev, [app]: !prev[app] }))
  }

  return (
    <div className="rcp person-page">
      {crumb}

      <header className="rcp-head">
        <div className="rcp-title-row">
          <h1 className="rcp-title">{detail.name}</h1>
        </div>
        <div className="rcp-meta">
          <StatusPill tone={statusBadge.tone} label={statusBadge.label} />
          {detail.email && <span className="rcp-fact mono">{detail.email}</span>}
          {!detail.email && isUnmanagedPerson(detail) && (
            <span className="rcp-fact">Not in {theIdp()}</span>
          )}
          {headerFacts.length > 0 && (
            <span className="rcp-fact">{headerFacts.join(' · ')}</span>
          )}
          {standingPrivs.map((sp) => (
            <span
              key={`${sp.app}:${sp.privilege}`}
              className="rcp-fact person-priv-fact"
            >
              {sp.privilege} ({sp.app_label})
            </span>
          ))}
          <span className="rcp-fact person-meta-tools">
            {uniqueTools.map((ut) => (
              <ToolIcon
                key={`${ut.app}:${ut.source}`}
                tool={accountTool(ut.app, ut.source)}
                size={14}
              />
            ))}
            <span>
              {detail.tools.length} {detail.tools.length === 1 ? 'account' : 'accounts'}
            </span>
          </span>
        </div>
      </header>

      <Tabs value={tab} onValueChange={(v) => setTab(v as PersonTab)}>
        <TabsList className="tabbar">
          <TabsTab value="access" className="tabbar-item">
            <span>Access &amp; groups</span>
            <span className="tab-count">{totalResourceRows}</span>
          </TabsTab>
          <TabsTab value="attributes" className="tabbar-item">
            <span>Attributes</span>
            <span className="tab-count">{allAttributes.length}</span>
          </TabsTab>
          <TabsTab value="accounts" className="tabbar-item">
            <span>Accounts</span>
            <span className="tab-count">{detail.tools.length}</span>
          </TabsTab>
        </TabsList>

        <TabsPanel value="access" className="person-access">
          {toolGroups.length === 0 ? (
            <div className="empty">No integrations or group memberships recorded for this user.</div>
          ) : (
            <div className="person-card-table">
              <table className="data-table person-access-table">
                <thead>
                  <tr>
                    <th scope="col">Integration / Resource</th>
                    <th scope="col">Resource type</th>
                    <th scope="col">Granted by</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {toolGroups.map((tg) => {
                    const isOpen = Boolean(openTools[tg.app])
                    const hasExpandable = tg.rows.length > 0 || tg.unreadableGroups
                    return (
                      <ToolGroupRows
                        key={tg.app}
                        group={tg}
                        isOpen={isOpen}
                        hasExpandable={hasExpandable}
                        onToggle={() => toggleTool(tg.app)}
                        personFilter={personFilterObj}
                        onOpenTest={onOpenTest}
                      />
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </TabsPanel>

        <TabsPanel value="attributes">
          <div className="person-card-table">
            <div className="person-attr-toolbar">
              <div className="person-attr-pills" role="group" aria-label="Filter by integration">
                {attrToolOptions.map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    className={`person-attr-pill${attrTool === k ? ' active' : ''}`}
                    aria-pressed={attrTool === k}
                    onClick={() => setAttrTool(k)}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <InputGroup className="field search-field person-attr-search">
                <span aria-hidden="true">⌕</span>
                <Input
                  type="search"
                  value={attrQuery}
                  onValueChange={(val) => setAttrQuery(val)}
                  placeholder="Search attributes…"
                  aria-label="Search attributes"
                />
                <InputClear className="search-clear" aria-label="Clear search">
                  ×
                </InputClear>
              </InputGroup>
            </div>
            {filteredAttributes.length === 0 ? (
              <div className="empty">No matching attributes.</div>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Attribute</th>
                    <th scope="col">Value</th>
                    <th scope="col">Source</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAttributes.map((a) => (
                    <tr key={a.key}>
                      <td>{a.name}</td>
                      <td className="mono">{a.value}</td>
                      <td>
                        <span className="pane-tool">
                          <ToolIcon tool={accountTool(a.app, a.source)} size={14} />
                          <span>{a.toolName}</span>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </TabsPanel>

        <TabsPanel value="accounts">
          <div className="person-card-table">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Integration</th>
                  <th scope="col">Account ID</th>
                  <th scope="col">Privilege</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last sign-in</th>
                  <th scope="col">Read</th>
                </tr>
              </thead>
              <tbody>
                {detail.tools.map((t) => {
                  const priv = t.privilege ?? linkedPrivByKey.get(`${t.app}:${t.external_id}`) ?? null
                  const signInRaw = accountSignIn(t)
                  const signIn = signInRaw
                    ? ISO_TIME.test(signInRaw)
                      ? formatDateTime(signInRaw)
                      : signInRaw
                    : '—'
                  return (
                    <tr key={`${t.source}:${t.app}:${t.external_id}`}>
                      <td>
                        <span className="pane-tool">
                          <ToolIcon tool={accountTool(t.app, t.source)} size={14} />
                          <span>{accountToolName(t.app, t.source)}</span>
                        </span>
                      </td>
                      <td className="mono">{t.external_id}</td>
                      <td className={`mono${priv && priv.toLowerCase() !== 'guest' ? ' person-priv-cell' : ' muted'}`}>
                        {priv || '—'}
                      </td>
                      <td>
                        <StatusPill
                          tone={t.status === 'active' ? 'ok' : 'neutral'}
                          label={label('account', t.status)}
                        />
                      </td>
                      <td className="mono muted">{signIn}</td>
                      <td className="muted">{formatRelative(t.last_seen)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </TabsPanel>
      </Tabs>
    </div>
  )
}

function ToolGroupRows({
  group,
  isOpen,
  hasExpandable,
  onToggle,
  personFilter,
  onOpenTest,
}: {
  group: ToolGroup
  isOpen: boolean
  hasExpandable: boolean
  onToggle: () => void
  personFilter: PersonFilter
  onOpenTest: (testId: string, person: PersonFilter) => void
}) {
  return (
    <>
      <tr
        className={`person-tool-parent${hasExpandable ? ' expandable' : ''}`}
        onClick={hasExpandable ? onToggle : undefined}
      >
        <td>
          <button
            type="button"
            className="person-tool-toggle"
            disabled={!hasExpandable}
            aria-expanded={hasExpandable ? isOpen : undefined}
            onClick={(e) => {
              e.stopPropagation()
              if (hasExpandable) onToggle()
            }}
          >
            <span className="person-tool-caret" aria-hidden="true">
              {hasExpandable ? (isOpen ? '▾' : '▸') : '·'}
            </span>
            <ToolIcon tool={accountTool(group.app, group.source)} size={15} />
            <span className="person-tool-name">{group.name}</span>
            {group.accounts.length > 1 && (
              <span className="person-acct-badge">{group.accounts.length} accounts</span>
            )}
          </button>
        </td>
        <td className="muted">—</td>
        <td className="muted">—</td>
        <td>
          <StatusPill tone={group.rollupTone} label={group.rollupLabel} />
        </td>
      </tr>

      {isOpen && group.unreadableGroups && (
        <tr className="person-unreadable-row">
          <td colSpan={4} className="person-unreadable-cell">
            <span className="person-tree-branch" aria-hidden="true">
              └
            </span>
            This integration cannot read groups for this app.
          </td>
        </tr>
      )}

      {isOpen &&
        group.rows.map((row) => {
          const testHref = `${buildPath(null, 'findings', row.testId)}${
            personFilter.id ? `?person=${encodeURIComponent(personFilter.id)}` : ''
          }`
          const open = () => onOpenTest(row.testId, personFilter)
          return (
            <tr
              key={row.id}
              className="person-resource-row"
              onClick={open}
            >
              <td className="person-resource-cell">
                <span className="person-tree-branch" aria-hidden="true">
                  └
                </span>
                <a
                  href={testHref}
                  className="person-resource-link mono"
                  onClick={(e) => {
                    e.stopPropagation()
                    inApp(open)(e)
                  }}
                >
                  {row.name}
                </a>
                {row.accountHint && (
                  <span className="person-account-hint mono">({row.accountHint})</span>
                )}
              </td>
              <td>
                <span className="person-type-chip">{row.resourceType}</span>
              </td>
              <td className="mono muted">{row.grantedBy}</td>
              <td>
                <div className="person-status-action">
                  <StatusPill tone={row.statusTone} label={row.statusLabel} />
                  <span className="person-row-arrow mono" aria-hidden="true">
                    →
                  </span>
                </div>
              </td>
            </tr>
          )
        })}
    </>
  )
}
