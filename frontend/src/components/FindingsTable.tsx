import { Checkbox, CheckboxIndicator } from '@ui-sdk/react/checkbox'
import { formatAge } from '../format'
import { appLabel, label } from '../labels'
import { subjectKey } from '../subject'
import { toolForApp } from '../tools'
import type { ActionKind, Finding } from '../types'
import { safeHttpUrl } from '../url'
import { PersonPicker } from './PersonPicker'
import { RowMenu } from './RowMenu'
import { StatusChip, TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'

const ACTION_LABEL: Record<ActionKind, string> = {
  acknowledge: 'Acknowledge',
  mute: 'Mute',
  assign: 'Assign',
  reopen: 'Open again',
}

function actionsFor(status: string): ActionKind[] {
  if (status === 'open') return ['acknowledge', 'mute', 'assign']
  if (status === 'acknowledged') return ['mute', 'assign', 'reopen']
  if (status === 'muted') return ['assign', 'reopen']
  if (status === 'accepted') return []
  return ['reopen']
}

interface FindingsTableProps {
  shownFindings: Finding[]
  status: string
  canWrite: boolean
  canEditSpec: boolean
  selected: Set<string>
  setSelected: (next: Set<string>) => void
  toggle: (id: string, on: boolean) => void
  bulkAssignee: string
  setBulkAssignee: (value: string) => void
  bulkBusy: boolean
  runBulk: (action: ActionKind) => Promise<void>
  onOpenGrant: (grantId: string) => void
  perform: (kind: ActionKind, finding: Finding, values: { assignee?: string; note?: string; minutes?: number }) => Promise<void>
  onOpenActionDialog: (finding: Finding, kind: Exclude<ActionKind, 'reopen'>) => void
  onOpenAddBaseline: (finding: Finding) => void
}

export function FindingsTable({
  shownFindings,
  status,
  canWrite,
  canEditSpec,
  selected,
  setSelected,
  toggle,
  bulkAssignee,
  setBulkAssignee,
  bulkBusy,
  runBulk,
  onOpenGrant,
  perform,
  onOpenActionDialog,
  onOpenAddBaseline,
}: FindingsTableProps) {
  return (
    <>
      {canWrite && selected.size > 0 && (
        <div className="bulk-bar" role="region" aria-label="Actions for the selected findings">
          <strong>{selected.size} selected</strong>
          <PersonPicker
            label="Assignee for the selected findings"
            value={bulkAssignee}
            onChange={setBulkAssignee}
            placeholder="Assignee (for Assign)"
            maxLength={120}
          />
          <button type="button" className="btn small" disabled={bulkBusy} onClick={() => void runBulk('acknowledge')}>
            Acknowledge
          </button>
          <button type="button" className="btn small" disabled={bulkBusy} onClick={() => void runBulk('mute')}>
            Mute for 4 hours
          </button>
          <button type="button" className="btn small" disabled={bulkBusy} onClick={() => void runBulk('assign')}>
            Assign
          </button>
          <button type="button" className="btn small ghost" disabled={bulkBusy} onClick={() => void runBulk('reopen')}>
            Open again
          </button>
          <button type="button" className="btn small ghost" disabled={bulkBusy} onClick={() => setSelected(new Set())}>
            Clear the selection
          </button>
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {canWrite && (
                <th className="select-col">
                  <Checkbox
                    className="checkbox"
                    aria-label="Select all findings in the list"
                    checked={shownFindings.length > 0 && shownFindings.every((f) => selected.has(f.id))}
                    onCheckedChange={(next) =>
                      setSelected(next === true ? new Set(shownFindings.map((f) => f.id)) : new Set())
                    }
                  >
                    <CheckboxIndicator className="checkbox-indicator">✓</CheckboxIndicator>
                  </Checkbox>
                </th>
              )}
              <th>Status</th>
              <th>Person</th>
              <th>Kind</th>
              <th>Phase</th>
              {status === 'all' && <th>Workflow</th>}
              <th>Age</th>
              <th>Assignee</th>
              {canWrite && (
                <th className="align-right">
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {shownFindings.map((finding) => (
              <tr
                key={finding.id}
                className="clickable"
                title="Open the grant trace"
                onClick={() => onOpenGrant(subjectKey(finding))}
              >
                {canWrite && (
                  <td className="select-col" onClick={(event) => event.stopPropagation()}>
                    <Checkbox
                      className="checkbox"
                      aria-label={`Select the finding for ${finding.grant?.person.name ?? finding.id}`}
                      checked={selected.has(finding.id)}
                      onCheckedChange={(next) => toggle(finding.id, next === true)}
                    >
                      <CheckboxIndicator className="checkbox-indicator">✓</CheckboxIndicator>
                    </Checkbox>
                  </td>
                )}
                <td>
                  <TestStatusPill phase={finding.phase} status={finding.status} />
                </td>
                <td>
                  <button
                    type="button"
                    className="link-btn cell-title"
                    onClick={(event) => {
                      event.stopPropagation()
                      onOpenGrant(subjectKey(finding))
                    }}
                  >
                    {finding.grant?.person.name ?? 'Unknown person'}
                  </button>
                  <div className="list-sub app-line">
                    {finding.grant && <ToolIcon tool={toolForApp(finding.grant.app)} size={13} />}
                    {finding.grant ? `${appLabel(finding.grant.app)} · ${finding.grant.group}` : subjectKey(finding)}
                  </div>
                </td>
                <td>
                  <div className="cell-title">{label('kind', finding.kind)}</div>
                  <div className="list-sub">{finding.hop.name}</div>
                  {finding.vendor_incident && (
                    <div className="list-sub">
                      {safeHttpUrl(finding.vendor_incident.url) ? (
                        <a
                          className="incident-flag"
                          href={safeHttpUrl(finding.vendor_incident.url)!}
                          target="_blank"
                          rel="noreferrer"
                          title={finding.vendor_incident.title}
                          onClick={(event) => event.stopPropagation()}
                        >
                          ⚠ vendor incident
                        </a>
                      ) : (
                        <span className="incident-flag" title={finding.vendor_incident.title}>
                          ⚠ vendor incident
                        </span>
                      )}
                    </div>
                  )}
                </td>
                <td>
                  <StatusChip kind="phase" value={finding.phase ?? 'no_sla'} />
                </td>
                {status === 'all' && (
                  <td>
                    <StatusChip kind="status" value={finding.status} />
                  </td>
                )}
                <td className="muted">{formatAge(finding.age_minutes)}</td>
                <td className="muted">
                  {finding.assignee ?? '—'}
                </td>
                {canWrite && (
                  <td className="align-right" onClick={(event) => event.stopPropagation()}>
                    <RowMenu
                      label={`Actions for the finding of ${finding.grant?.person.name ?? finding.id}`}
                      items={[
                        ...actionsFor(finding.status).map((action) => ({
                          key: action,
                          text: ACTION_LABEL[action],
                          run: () => {
                            if (action === 'reopen') void perform('reopen', finding, {}).catch(() => undefined)
                            else onOpenActionDialog(finding, action)
                          },
                        })),
                        ...(canEditSpec && finding.kind === 'stale_access' && finding.status !== 'closed'
                          ? [{ key: 'baseline', text: 'Add to baseline', run: () => onOpenAddBaseline(finding) }]
                          : []),
                      ]}
                    />
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
