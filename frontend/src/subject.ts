/**
 * M1: a finding is about an access (a grant) or a risk. The drawer takes one
 * key for both: the grant id, or "risk:" and the risk id. The URL says which
 * (?grant=<id> or ?risk=<id>).
 */
const RISK = 'risk:'

export function subjectKey(item: { grant_id?: string | null; risk_id?: string | null }): string {
  return item.risk_id ? RISK + item.risk_id : (item.grant_id ?? '')
}

export function isRiskKey(key: string): boolean {
  return key.startsWith(RISK)
}

export function riskIdOf(key: string): string {
  return key.slice(RISK.length)
}

/** The query parameter for a key: ["risk", id] or ["grant", id]. */
export function subjectParam(key: string): [string, string] {
  return isRiskKey(key) ? ['risk', riskIdOf(key)] : ['grant', key]
}

export function subjectHref(key: string): string {
  const [name, value] = subjectParam(key)
  return `${window.location.pathname}?${name}=${encodeURIComponent(value)}`
}

export function subjectFromQuery(query: URLSearchParams): string | null {
  const risk = query.get('risk')
  return risk ? RISK + risk : query.get('grant')
}
