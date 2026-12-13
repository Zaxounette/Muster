import { appLabel } from './labels'
import type { Connector, ConnectorVerificationTest } from './types'

/** How many declared capabilities the last test read proved. */
export function proven(connector: Connector): { ok: number; total: number } {
  const total = connector.capabilities.length
  const ok = connector.capabilities.filter((c) => c.state === 'ok').length
  return { ok, total }
}

export function isAttentionConnector(connector: Connector): boolean {
  return (
    connector.enabled &&
    (connector.status === 'error' ||
      connector.status === 'degraded' ||
      connector.status === 'misconfigured')
  )
}

/** Verification tests powered (enabled) or unlocked (available) by a connector. */
export function connectorTests(connector: Connector): ConnectorVerificationTest[] {
  if (connector.tests && connector.tests.length > 0) {
    return connector.tests
  }
  const items: ConnectorVerificationTest[] = []
  const seen = new Set<string>()
  const push = (item: ConnectorVerificationTest) => {
    const key = item.title.toLowerCase()
    if (seen.has(key)) return
    seen.add(key)
    items.push(item)
  }

  for (const app of connector.apps) {
    const name = appLabel(app)
    push({ title: `Active baseline access (${name})`, kind: 'Access', lifecycle: 'active' })
    push({ title: `Leaver access removal (${name})`, kind: 'Access', lifecycle: 'leaver' })
  }

  for (const cap of connector.capabilities) {
    const isAccessCap = /group|member|iam|role|push|directory|user|grant|binding/i.test(
      `${cap.key} ${cap.label} ${cap.proves}`,
    )
    push({
      title: cap.label,
      kind: isAccessCap ? 'Access' : 'Risk',
    })
  }

  return items
}
