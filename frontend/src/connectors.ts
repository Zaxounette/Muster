import type { Connector } from './types'

/** How many declared capabilities the last test read proved. */
export function proven(connector: Connector): { ok: number; total: number } {
  const total = connector.capabilities.length
  const ok = connector.capabilities.filter((c) => c.state === 'ok').length
  return { ok, total }
}
