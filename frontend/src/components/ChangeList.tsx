import { formatDateTime, formatRelative } from '../format'
import { TOOL_NAMES, toolForApp } from '../tools'
import type { ChangeRecord } from '../types'
import { RawResponse } from './RawResponse'
import { ToolIcon } from './ToolIcon'

const SOURCE_LOG: Record<string, string> = {
  okta: 'Okta System Log',
  workspace: 'Google Workspace admin audit log',
}

const ACTION_LABELS: Record<string, string> = {
  'application.provision.group_push.push_memberships': 'Group push membership sync',
  'application.provision.group_push.mapping.update': 'Group push mapping updated',
  'application.provision.group_push.mapping.create': 'Group push mapping created',
  'application.provision.group_push.mapping.delete': 'Group push mapping deleted',
  'group.user_membership.add': 'User added to group',
  'group.user_membership.remove': 'User removed from group',
  'group.rule.update': 'Group rule updated',
  'group.rule.create': 'Group rule created',
  'group.rule.delete': 'Group rule deleted',
  'user.lifecycle.deactivate': 'User deactivated',
  'user.lifecycle.suspend': 'User suspended',
  'user.lifecycle.activate': 'User activated',
  'application.user_membership.add': 'User assigned to app',
  'application.user_membership.remove': 'User unassigned from app',
}

function humanizeAction(action: string): string {
  if (!action) return ''
  if (ACTION_LABELS[action]) return ACTION_LABELS[action]
  const lastParts = action.split('.').slice(-2).join(' ').replace(/[_-]+/g, ' ').trim().toLowerCase()
  if (!lastParts) return action
  return lastParts.charAt(0).toUpperCase() + lastParts.slice(1)
}

function sourceName(source: string): string {
  if (SOURCE_LOG[source]) return SOURCE_LOG[source]
  const tool = toolForApp(source)
  return tool === 'generic' ? source : TOOL_NAMES[tool]
}

interface ChangeListProps {
  changes: ChangeRecord[]
  /** True when the grant has a current problem: explains "likely cause". */
  broken: boolean
}

/** What changed for a grant, newest first, with the exact vendor event. */
export function ChangeList({ changes, broken }: ChangeListProps) {
  const likely = changes.filter((change) => change.likely_cause)
  return (
    <div className="aside-box">
      <h3>
        What changed <span className="muted">· {changes.length} in 30 days</span>
      </h3>
      {changes.length === 0 ? (
        <p className="history-sub">
          No changes recorded for this group or user in the last 30 days. Audit logs are not yet available for all integrations.
        </p>
      ) : (
        <>
          {broken && likely.length > 0 && (
            <p className="history-sub">
              Likely cause indicates a change to this group or user shortly before the issue appeared. Correlation only, not proof.
            </p>
          )}
          <ol className="change-list">
            {changes.map((change) => {
              const eventLabel = humanizeAction(change.action)
              return (
                <li key={change.id} className={`change-row ${change.likely_cause ? 'likely' : ''}`}>
                  <span className="change-icon">
                    <ToolIcon tool={toolForApp(change.source)} size={16} />
                  </span>
                  <div className="change-main">
                    <div className="change-title">
                      <strong>{change.summary || eventLabel}</strong>
                      {change.likely_cause && <span className="cause-tag">likely cause</span>}
                      {change.outcome && change.outcome !== 'SUCCESS' && (
                        <span className="pill bad">
                          <span className="pill-dot" aria-hidden="true" />
                          {change.outcome}
                        </span>
                      )}
                    </div>
                    <p className="change-meta">
                      {formatRelative(change.occurred_at)} ({formatDateTime(change.occurred_at)}) · by{' '}
                      {change.actor || 'unknown actor'} · {sourceName(change.source)}
                      {change.summary && eventLabel && change.summary.toLowerCase() !== eventLabel.toLowerCase()
                        ? ` · ${eventLabel}`
                        : ''}
                    </p>
                    <RawResponse raw={change.raw} label="Show the event" />
                  </div>
                </li>
              )
            })}
          </ol>
        </>
      )}
    </div>
  )
}
