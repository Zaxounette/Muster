import { toolForApp } from '../tools'
import type { Connector, ConnectorStatus } from '../types'
import { ToolIcon } from './ToolIcon'

const STATUS_LABEL: Record<ConnectorStatus, string> = {
  healthy: 'Healthy',
  degraded: 'Needs attention',
  error: 'Failing',
  misconfigured: 'Misconfigured',
  unknown: 'Not checked yet',
  disabled: 'Not connected',
}

const STATUS_CLASS: Record<ConnectorStatus, string> = {
  healthy: 'ok',
  degraded: 'warn',
  error: 'bad',
  misconfigured: 'bad',
  unknown: 'neutral',
  disabled: 'neutral',
}

export function ConnectorStatusPill({ status }: { status: ConnectorStatus }) {
  return (
    <span className={`pill ${STATUS_CLASS[status]}`}>
      <span className="pill-dot" aria-hidden="true" />
      {STATUS_LABEL[status]}
    </span>
  )
}

/** Logos for a connector: its own tool, or the apps a multi-app plugin covers. */
export function ConnectorLogo({ connector, size = 28 }: { connector: Connector; size?: number }) {
  const own = toolForApp(connector.id)
  if (own !== 'generic') return <ToolIcon tool={own} size={size} />
  const apps = connector.apps.map(toolForApp).filter((t) => t !== 'generic')
  if (apps.length === 0) return <ToolIcon tool="generic" size={size} />
  return (
    <span className="logo-stack" aria-hidden="true">
      {apps.slice(0, 4).map((tool) => (
        <ToolIcon key={tool} tool={tool} size={Math.round(size * 0.5)} />
      ))}
    </span>
  )
}
