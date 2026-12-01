import { formatDateTime, formatRelative } from '../format'
import { TOOL_NAMES, toolForApp } from '../tools'
import type { ChangeRecord } from '../types'
import { RawResponse } from './RawResponse'
import { ToolIcon } from './ToolIcon'

const SOURCE_LOG: Record<string, string> = {
  okta: 'Okta System Log',
  workspace: 'Google Workspace admin audit log',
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
            {changes.map((change) => (
              <li key={change.id} className={`change-row ${change.likely_cause ? 'likely' : ''}`}>
                <span className="change-icon">
                  <ToolIcon tool={toolForApp(change.source)} size={16} />
                </span>
                <div className="change-main">
                  <div className="change-title">
                    <strong>{change.summary || change.action}</strong>
                    {change.likely_cause && <span className="cause-tag">likely cause</span>}
                    {change.outcome && change.outcome !== 'SUCCESS' && (
                      <span className="pill bad">
                        <span className="pill-dot" aria-hidden="true" />
                        {change.outcome}
                      </span>
                    )}
                    {change.synthetic && <span className="synthetic-tag">synthetic</span>}
                  </div>
                  <p className="change-meta">
                    {formatRelative(change.occurred_at)} ({formatDateTime(change.occurred_at)}) · by{' '}
                    {change.actor || 'unknown actor'} · {sourceName(change.source)} ·{' '}
                    <code>{change.action}</code>
                  </p>
                  <RawResponse raw={change.raw} label="Show the event" />
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  )
}
