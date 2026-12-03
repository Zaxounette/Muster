import { appLabel } from '../labels'
import { toolForApp } from '../tools'
import type { BaselineCondition, BaselineGrant, BaselinesResponse, ConditionOp } from '../types'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

const OP_LABEL: Record<ConditionOp, string> = {
  is: 'is',
  is_not: 'is not',
  is_one_of: 'is one of',
  is_not_one_of: 'is not one of',
}

function conditionText(c: BaselineCondition): string {
  const value = Array.isArray(c.value) ? c.value.join(', ') : c.value
  return `${c.attribute} ${OP_LABEL[c.op]} ${value}`
}

function grantText(g: BaselineGrant): string {
  const extra = g.role ?? (g.path && g.path !== 'auto' ? g.path : null)
  return extra ? `${g.group} · ${extra}` : g.group
}

interface BaselinesTableProps {
  data: BaselinesResponse | null
  error: string | null
  writable: boolean
  onEdit: (id: string | 'new') => void
  onOpenYaml: () => void
  onDiscover?: () => void
  discoverLoading?: boolean
}

export function BaselinesTable({
  data,
  error,
  writable,
  onEdit,
  onOpenYaml,
  onDiscover,
  discoverLoading = false,
}: BaselinesTableProps) {
  if (error && !data) return <div className="error-box"><span>{error}</span></div>
  if (!data) return <div className="panel-state">Loading baselines…</div>

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Baselines</h2>
        <span className="card-sub">Rules mapping user attributes to expected access.</span>
        <span className="bl-head-actions">
          {onDiscover && (
            <button type="button" className="btn" disabled={discoverLoading} onClick={onDiscover}>
              {discoverLoading ? 'Discovering…' : 'Discover baselines'}
            </button>
          )}
          <button type="button" className="btn" onClick={onOpenYaml}>
            Edit as YAML
          </button>
          {writable && (
            <button type="button" className="btn primary" onClick={() => onEdit('new')}>
              New baseline
            </button>
          )}
        </span>
      </div>

      <div className="table-wrap">
        <table aria-label="Baselines">
          <thead>
            <tr>
              <th>Baseline</th>
              <th>Who matches</th>
              <th>Gets</th>
              <th>Users</th>
              <th>Failing</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {data.baselines.map((row) => (
              <tr key={row.id}>
                <td className="bl-name">
                  {writable && row.conditions !== null ? (
                    <button type="button" className="link-btn" onClick={() => onEdit(row.id)}>
                      {row.id}
                    </button>
                  ) : (
                    row.id
                  )}
                </td>
                <td>
                  <div className="bl-chips">
                    {row.conditions ? (
                      row.conditions.map((c, i) => (
                        <span key={`${c.attribute}-${i}`} className="bl-chip-wrap">
                          {i > 0 && <span className="bl-and">AND</span>}
                          <span className="bl-chip">{conditionText(c)}</span>
                        </span>
                      ))
                    ) : (
                      <code className="bl-when">{row.when}</code>
                    )}
                  </div>
                </td>
                <td>
                  <div className="bl-chips bl-gets">
                    {row.grant.map((g, i) => (
                      <span key={`${g.app}-${g.group}-${i}`} className="bl-chip bl-access">
                        <ToolIcon tool={toolForApp(g.app)} size={14} />
                        <span className="sr-only">{appLabel(g.app)}:</span>
                        {grantText(g)}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="bl-num">{row.people}</td>
                <td>
                  <StatusPill tone={row.open_findings > 0 ? 'bad' : 'ok'} label={String(row.open_findings)} />
                </td>
                <td className="bl-actions">
                  {row.conditions === null ? (
                    <button type="button" className="btn small" onClick={onOpenYaml} title="This rule needs YAML">
                      Edit in YAML
                    </button>
                  ) : (
                    writable && (
                      <button
                        type="button"
                        className="btn small"
                        aria-label={`Edit ${row.id}`}
                        onClick={() => onEdit(row.id)}
                      >
                        Edit
                      </button>
                    )
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="hint bl-foot">
        This view and Edit as YAML change the same spec. Each publish makes a new version. A rule that this view cannot
        show opens in YAML. A publish from this view writes the YAML again, so comments in the YAML go.
      </p>
    </section>
  )
}
