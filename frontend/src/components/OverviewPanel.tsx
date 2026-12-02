import { theIdp } from '../idp'
import { useState } from 'react'
import type { MouseEvent, ReactNode } from 'react'
import { formatAge, formatRelative, percent } from '../format'
import type { ChainStat, Overview, StuckRootCause } from '../types'
import { StatusChip, TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'
import { chainTools, toolForApp } from '../tools'
import { appLabel, label, plural } from '../labels'
import { buildPath } from '../router'
import type { RoutePage } from '../router'
import { safeHttpUrl } from '../url'

// Overview as triage (design critique, board 1): what needs a person first,
// then the health numbers, each a link to the page that owns it.

export type OverviewTarget = 'findings' | 'grants' | 'coverage'

interface OverviewPanelProps {
  data: Overview
  /** Open a page; `search` gives the new page its own filters (for example "issues=risks"). */
  onNavigate: (page: OverviewTarget, search?: string) => void
  onOpenRootCause: (id: string) => void
  onOpenLeavers: () => void
}

/** A real link (copy, open in a new tab) that navigates inside the app on a plain click. */
function AppLink({ href, onGo, className, children }: { href: string; onGo: () => void; className?: string; children: ReactNode }) {
  const onClick = (event: MouseEvent) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    onGo()
  }
  return (
    <a href={href} className={className} onClick={onClick}>
      {children}
    </a>
  )
}

function SlaRatio({ cause }: { cause: StuckRootCause }) {
  const age = cause.oldest_age_minutes
  const sla = cause.sla_minutes
  if (!sla) return <strong>{formatAge(age)}</strong>
  const ratio = age / sla
  return (
    <span className="sla-age" title={`Oldest: ${formatAge(age)}. SLA: ${formatAge(sla)}.`}>
      <span className="sla-bar over" aria-hidden="true">
        <span style={{ width: '100%' }} />
      </span>
      <strong>{formatAge(age)}</strong>
      <span className="muted"> · {ratio.toFixed(1)}× SLA</span>
    </span>
  )
}

function NeedsActionCard({ data, onNavigate, onOpenRootCause }: Omit<OverviewPanelProps, 'onOpenLeavers'>) {
  const na = data.needs_action
  if (!na) return null
  const findingsHref = buildPath(data.product, 'findings')

  if (na.stuck === 0) {
    return (
      <section className="card triage calm" aria-labelledby="triage-title">
        <div className="triage-head">
          <div>
            <div className="triage-eyebrow">Needs action</div>
            <h2 className="triage-title" id="triage-title">
              No issue is past the {data.sla_minutes} min SLA
            </h2>
            <p className="triage-sub">
              {na.transient > 0
                ? `${plural(na.transient, 'issue')} can still arrive. The system checks ${na.transient === 1 ? 'it' : 'them'} again.`
                : 'All baseline access arrived, or the system cannot prove it yet.'}
            </p>
          </div>
        </div>
      </section>
    )
  }

  return (
    <section className="card triage" aria-labelledby="triage-title">
      <div className="triage-head">
        <div>
          <div className="triage-eyebrow">Needs action</div>
          <h2 className="triage-title" id="triage-title">
            {na.stuck === 1 ? '1 issue is' : `${na.stuck} issues are`} past the {data.sla_minutes} min SLA
          </h2>
          <p className="triage-sub">
            {na.people === 1 ? '1 user does' : `${na.people} users do`} not have their baseline access.
          </p>
        </div>
        <AppLink href={findingsHref} onGo={() => onNavigate('findings')} className="btn primary">
          Open tests
        </AppLink>
      </div>
      <table className="table triage-table">
        <thead>
          <tr>
            <th scope="col">Issue</th>
            <th scope="col">App</th>
            <th scope="col">Users</th>
            <th scope="col">Status</th>
            <th scope="col">Age</th>
            <th scope="col">Owner</th>
          </tr>
        </thead>
        <tbody>
          {[...na.top]
            .sort(
              (a, b) =>
                (b.oldest_age_minutes ?? 0) / (b.sla_minutes || 1) -
                (a.oldest_age_minutes ?? 0) / (a.sla_minutes || 1),
            )
            .map((cause) => (
            <tr key={cause.id}>
              <td>
                <AppLink
                  href={buildPath(data.product, 'findings', cause.id)}
                  onGo={() => onOpenRootCause(cause.id)}
                  className="triage-link"
                >
                  {cause.title ?? (
                    <>
                      {label('step', cause.root.kind)} · <span className="mono">{cause.group}</span>
                    </>
                  )}
                </AppLink>
              </td>
              <td>
                <span className="vendor-app">
                  <ToolIcon tool={toolForApp(cause.app)} size={15} />
                  {appLabel(cause.app)}
                </span>
              </td>
              <td>
                <strong>{cause.blast_radius.affected}</strong>
                <span className="muted"> of {cause.blast_radius.expected}</span>
              </td>
              <td>
                <TestStatusPill
                  phase="stuck"
                  status="open"
                  overdueMinutes={
                    cause.sla_minutes
                      ? Math.max(0, (cause.oldest_age_minutes ?? 0) - cause.sla_minutes)
                      : cause.oldest_age_minutes
                  }
                />
              </td>
              <td>
                <SlaRatio cause={cause} />
              </td>
              <td className={cause.owner || cause.assignees.length ? '' : 'muted'}>
                {cause.assignees[0] ?? cause.owner ?? 'Unassigned'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {na.stuck > na.top.length && (
        <div className="triage-more">
          <AppLink
            href={`${findingsHref}?status=failing&phase=stuck`}
            onGo={() => onNavigate('findings', 'status=failing&phase=stuck')}
          >
            Show all {na.stuck} past-SLA issues
          </AppLink>
        </div>
      )}
    </section>
  )
}

/** "<app> account" chains are accounts the IdP does not know: one row. */
function foldChains(chains: ChainStat[]): (ChainStat & { apps?: string[] })[] {
  const managed = chains.filter((c) => !c.chain.endsWith(' account'))
  const outside = chains.filter((c) => c.chain.endsWith(' account'))
  if (!outside.length) return managed
  const sum = (key: 'total' | 'conformant' | 'drifted' | 'unverifiable') => outside.reduce((n, c) => n + c[key], 0)
  const total = sum('total')
  return [
    ...managed,
    {
      chain: `Accounts outside ${theIdp()}`,
      total,
      conformant: sum('conformant'),
      drifted: sum('drifted'),
      unverifiable: sum('unverifiable'),
      conformance_pct: total ? (100 * sum('conformant')) / total : 0,
      apps: outside.map((c) => appLabel(c.chain.replace(/ account$/, ''))),
    },
  ]
}

function ChainHealth({ chains }: { chains: ChainStat[] }) {
  const rows = foldChains(chains)
  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2 className="card-title">Chain health</h2>
          <span className="card-sub">Verification results by provisioning chain.</span>
        </div>
        {rows.length > 0 && (
          <div className="chain-legend" aria-hidden="true">
            <span><i className="good" /> Passing</span>
            <span><i className="bad" /> Failing</span>
            <span><i className="unk" /> Not provable</span>
          </div>
        )}
      </div>
      {rows.length === 0 && <div className="empty">No access checks have run yet.</div>}
      {rows.map((chain) => {
        const total = chain.total || 1
        const parts = [
          { key: 'good', n: chain.conformant, text: 'passing' },
          { key: 'bad', n: chain.drifted, text: 'failing' },
          { key: 'unk', n: chain.unverifiable, text: 'not provable' },
        ].filter((p) => p.n > 0)
        const summary = parts.map((p) => `${p.n} ${p.text}`).join(' · ')
        const outside = chain.apps
        return (
          <div className="chain-row" key={chain.chain}>
            <div className="chain-name">
              <div className="chain-title">
                {!outside &&
                  chainTools(chain.chain).map((tool, index) => (
                    <ToolIcon key={`${tool}-${index}`} tool={tool} size={15} />
                  ))}
                {chain.chain}
              </div>
              <div className="list-sub">
                {plural(chain.total, 'access', 'access items')}
                {outside ? ` · ${outside.join(', ')}` : ''}
              </div>
            </div>
            <div className="chain-stack" role="img" aria-label={`${chain.chain}: ${summary}`}>
              {parts.map((p) => (
                <i key={p.key} className={p.key} style={{ width: `${(100 * p.n) / total}%` }} />
              ))}
            </div>
            <div className="chain-meta">
              {parts.map((p, i) => (
                <span key={p.key}>
                  {i > 0 && <span className="muted"> · </span>}
                  <strong className={p.key === 'bad' ? 'text-bad' : undefined}>{p.n}</strong> {p.text}
                </span>
              ))}
            </div>
          </div>
        )
      })}
    </section>
  )
}

function VendorLine({ data }: { data: Overview }) {
  const [open, setOpen] = useState(false)
  const vendors = data.vendor_status ?? []
  if (vendors.length === 0) return null
  // idle (no failed chain, so no poll) and operational are calm; unknown is a status page read error.
  const failing = vendors.filter((v) => v.state === 'degraded' || v.state === 'outage')
  return (
    <section className="card vendor-line">
      <div className="vendor-line-head">
        <span className={`vendor-dot ${failing.length ? 'warn' : 'good'}`} aria-hidden="true">
          {failing.length ? '!' : '✓'}
        </span>
        <span className="vendor-line-text">
          {failing.length ? (
            <strong>
              {failing.length === 1
                ? `${appLabel(failing[0].app)} reports a problem.`
                : `${failing.length} vendors report a problem.`}
            </strong>
          ) : (
            <strong>No active vendor incidents.</strong>
          )}{' '}
          <span className="muted">
            The system reads a status page only when a chain fails. Incidents explain failed reads. They never
            clear drift.
          </span>
        </span>
        <button type="button" className="btn ghost small" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? 'Hide vendor status' : 'Show vendor status'}
        </button>
      </div>
      {open &&
        vendors.map((vendor) => (
          <div className="list-row" key={vendor.app}>
            <div className="list-main">
              <div className="list-title vendor-app">
                <ToolIcon tool={toolForApp(vendor.app)} size={15} />
                {appLabel(vendor.app)}
              </div>
              <div className="list-sub">
                {vendor.state === 'idle'
                  ? 'The system did not read this status page yet.'
                  : vendor.state === 'unknown'
                    ? 'The system cannot read the status page.'
                    : vendor.summary}
              </div>
            </div>
            <div className="list-right">
              <StatusChip kind="status" value={vendor.state} />
              {vendor.checked_at && <span className="muted">{formatRelative(vendor.checked_at)}</span>}
              {safeHttpUrl(vendor.url) && (
                <a className="status-link" href={safeHttpUrl(vendor.url)!} target="_blank" rel="noreferrer">
                  Source ↗
                </a>
              )}
            </div>
          </div>
        ))}
    </section>
  )
}

export function OverviewPanel({ data, onNavigate, onOpenRootCause, onOpenLeavers }: OverviewPanelProps) {
  const total = data.grants.total
  const conformant = data.grants.by_result.conformant ?? 0
  const verified = data.grants.by_verification.verified_at_app ?? 0
  const incidents = data.active_incidents ?? []
  const product = data.product
  const transient = data.needs_action?.transient ?? 0
  const leavers = data.leavers
  const href = (page: RoutePage) => buildPath(product, page)

  return (
    <>
      {incidents.map((incident) => (
        <div className="incident-banner" key={`${incident.app}:${incident.title}`}>
          <strong>{label('impact', incident.impact)} vendor incident</strong>
          <span className="incident-title">{incident.title}</span>
          <span className="muted">
            {appLabel(incident.app)} · started {formatRelative(incident.started_at)}
          </span>
          {safeHttpUrl(incident.url) && (
            <a href={safeHttpUrl(incident.url)!} target="_blank" rel="noreferrer">
              Status page ↗
            </a>
          )}
          <span className="incident-caveat">Context only. Each finding uses its own evidence.</span>
        </div>
      ))}

      <NeedsActionCard data={data} onNavigate={onNavigate} onOpenRootCause={onOpenRootCause} />

      {(data.needs_action?.risks_open ?? 0) > 0 && (
        <div className="leavers-line" role="status">
          <span>
            <strong>Risks:</strong> {plural(data.needs_action?.risks_open ?? 0, 'risk')}{' '}
            {(data.needs_action?.risks_open ?? 0) === 1 ? 'is' : 'are'} open. A risk is configuration or an account
            that can cause missing access or a leak.
          </span>
          <AppLink href={`${href('findings')}?kind=risk`} onGo={() => onNavigate('findings', 'kind=risk')}>
            Open the risks
          </AppLink>
        </div>
      )}

      {leavers && leavers.open > 0 && (
        <div className="leavers-line" role="status">
          <span>
            <strong>Leavers:</strong>{' '}
            {leavers.stuck > 0
              ? `${plural(leavers.stuck, 'access')} ${leavers.stuck === 1 ? 'remains' : 'remain'} after the SLA.`
              : `${plural(leavers.open, 'access')} ${leavers.open === 1 ? 'is' : 'are'} not removed yet, inside the SLA.`}
          </span>
          <AppLink href={buildPath('leavers', 'leaver-findings')} onGo={onOpenLeavers}>
            Open the leaver issues
          </AppLink>
        </div>
      )}

      <div className="kpis kpis-3">
        <AppLink
          href={`${href('findings')}?status=failing&phase=transient`}
          onGo={() => onNavigate('findings', 'status=failing&phase=transient')}
          className="card kpi kpi-link"
        >
          <div className="kpi-label">Inside the SLA</div>
          <div className="kpi-value">{transient}</div>
          <div className="kpi-sub">Issues that can still arrive. The system checks them again.</div>
        </AppLink>
        <AppLink href={href('grants')} onGo={() => onNavigate('grants')} className="card kpi kpi-link">
          <div className="kpi-label">Passing</div>
          <div className="kpi-value">{percent(conformant, total)}</div>
          <div className="kpi-sub">
            {conformant} of {plural(total, 'access', 'access items')} arrived as the baselines say.
          </div>
        </AppLink>
        <AppLink href={href('coverage')} onGo={() => onNavigate('coverage')} className="card kpi kpi-link">
          <div className="kpi-label">Proven at the app</div>
          <div className="kpi-value">{percent(verified, total)}</div>
          <div className="kpi-sub">
            {verified} of {plural(total, 'access', 'access items')}. Open Proof strength to prove more.
          </div>
        </AppLink>
      </div>

      <ChainHealth chains={data.chains} />

      <VendorLine data={data} />
    </>
  )
}
