import type { BaselineCondition, BaselineGrant, ConditionOp } from '../types'

export const BASELINE_ID_RE = /^[a-z0-9][a-z0-9._-]{0,79}$/
export const ATTRIBUTE_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

export const OP_LABEL: Record<ConditionOp, string> = {
  is: 'is',
  is_not: 'is not',
  is_one_of: 'is one of',
  is_not_one_of: 'is not one of',
}

export interface CondRow {
  attribute: string
  op: ConditionOp
  /** Text; for "one of" / "not one of", values separated by commas. */
  value: string
}

export const SAMPLE_PASTE_YAML = `id: eng-platform
when: 'department == "Engineering" and workerType == "Employee"'
grant:
  - app: workspace
    group: eng-platform
    role: member
  - app: gcp
    path: group
    group: eng-platform
    binding: roles/container.developer
    scope: projects/platform-prod
  - app: slack
    group: eng-oncall
    role: member`

export function conditionsToRows(conditions: BaselineCondition[]): CondRow[] {
  return conditions.map((c) => ({
    attribute: c.attribute,
    op: c.op,
    value: Array.isArray(c.value) ? c.value.join(', ') : c.value,
  }))
}

/** Build a canonical `when` expression from visual rows; null when incomplete. */
export function buildWhenExpr(rows: CondRow[]): string | null {
  if (rows.length === 0) return null
  const parts: string[] = []
  for (const row of rows) {
    const attr = row.attribute.trim()
    const val = row.value.trim()
    if (!ATTRIBUTE_RE.test(attr) || !val) return null
    if (row.op === 'is' || row.op === 'is_not') {
      parts.push(`${attr} ${row.op === 'is' ? '==' : '!='} ${JSON.stringify(val)}`)
    } else {
      const values = val
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
      if (values.length === 0) return null
      parts.push(
        `${attr} ${row.op === 'is_one_of' ? 'in' : 'not in'} [${values.map((v) => JSON.stringify(v)).join(', ')}]`,
      )
    }
  }
  return parts.join(' and ')
}

/** Build a partial `when` string for YAML preview (skips incomplete rows). */
export function buildWhenPartial(rows: CondRow[]): string {
  const parts: string[] = []
  for (const row of rows) {
    const attr = row.attribute.trim()
    const val = row.value.trim()
    if (!attr || !val) continue
    if (row.op === 'is' || row.op === 'is_not') {
      parts.push(`${attr} ${row.op === 'is' ? '==' : '!='} ${JSON.stringify(val)}`)
    } else {
      const values = val
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
      if (values.length > 0) {
        parts.push(
          `${attr} ${row.op === 'is_one_of' ? 'in' : 'not in'} [${values.map((v) => JSON.stringify(v)).join(', ')}]`,
        )
      }
    }
  }
  return parts.join(' and ')
}

/** Split top-level `and` / `&&` outside quoted string literals, brackets, and parentheses. */
function splitTopConjunctions(expr: string): string[] {
  const parts: string[] = []
  let cur = ''
  let quote: string | null = null
  let bracketDepth = 0
  let parenDepth = 0
  for (let i = 0; i < expr.length; i++) {
    const ch = expr[i]
    if (quote) {
      cur += ch
      if (ch === '\\' && i + 1 < expr.length) {
        cur += expr[++i]
        continue
      }
      if (ch === quote) quote = null
      continue
    }
    if (ch === '"' || ch === "'") {
      quote = ch
      cur += ch
      continue
    }
    if (ch === '[') {
      bracketDepth++
      cur += ch
      continue
    }
    if (ch === ']') {
      bracketDepth = Math.max(0, bracketDepth - 1)
      cur += ch
      continue
    }
    if (ch === '(') {
      parenDepth++
      cur += ch
      continue
    }
    if (ch === ')') {
      parenDepth = Math.max(0, parenDepth - 1)
      cur += ch
      continue
    }
    if (bracketDepth === 0 && parenDepth === 0) {
      if (ch === '&' && expr[i + 1] === '&') {
        parts.push(cur.trim())
        cur = ''
        i++
        continue
      }
      const rest = expr.slice(i)
      const andMatch = rest.match(/^\s+and\s+/i)
      if (andMatch) {
        parts.push(cur.trim())
        cur = ''
        i += andMatch[0].length - 1
        continue
      }
    }
    cur += ch
  }
  if (cur.trim()) parts.push(cur.trim())
  return parts
}

/**
 * Parse both CEL (`&&`, `!(attr in [...])`) and legacy (`and`, `not in`) into
 * visual condition rows. Returns `{ ok: false }` for `||` or complex parentheses.
 */
export function parseWhenExpr(expr: string): { ok: boolean; conditions: CondRow[] } {
  const trimmed = (expr || '').trim()
  if (!trimmed) return { ok: true, conditions: [] }
  if (/\|\||\s+or\s+/i.test(trimmed)) return { ok: false, conditions: [] }

  const clauses = splitTopConjunctions(trimmed)
  const out: CondRow[] = []
  for (const raw of clauses) {
    let clause = raw.trim()
    let negatedIn = false
    const negMatch = clause.match(/^!\s*\(\s*(.+)\s*\)$/)
    if (negMatch) {
      clause = negMatch[1].trim()
      negatedIn = true
    }
    if (/[()]/.test(clause)) return { ok: false, conditions: [] }

    if (!negatedIn) {
      const eqMatch = clause.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*(==|!=)\s*(?:"([^"]*)"|'([^']*)')$/)
      if (eqMatch) {
        out.push({
          attribute: eqMatch[1],
          op: eqMatch[2] === '==' ? 'is' : 'is_not',
          value: eqMatch[3] ?? eqMatch[4] ?? '',
        })
        continue
      }
    }

    const inMatch = clause.match(/^([A-Za-z_][A-Za-z0-9_]*)\s+(in|not\s+in)\s+\[([^\]]*)\]$/)
    if (inMatch) {
      const vals = inMatch[3]
        .split(',')
        .map((s) => s.trim().replace(/^["']|["']$/g, ''))
        .filter(Boolean)
      const isNotIn = negatedIn ? inMatch[2] === 'in' : inMatch[2] !== 'in'
      out.push({
        attribute: inMatch[1],
        op: isNotIn ? 'is_not_one_of' : 'is_one_of',
        value: vals.join(', '),
      })
      continue
    }

    return { ok: false, conditions: [] }
  }
  return { ok: true, conditions: out }
}

/** Serialize a single baseline to clean YAML (`id`, `when`, `grant`). */
export function serializeBaselineYaml(id: string, when: string, grants: BaselineGrant[]): string {
  const lines = [`id: ${id || 'new-baseline'}`, `when: '${when}'`]
  if (grants.length === 0) {
    lines.push('grant: []')
  } else {
    lines.push('grant:')
    for (const g of grants) {
      lines.push(`  - app: ${g.app}`)
      if (g.app === 'gcp') {
        if (g.path && g.path !== 'auto') lines.push(`    path: ${g.path}`)
        lines.push(`    group: ${g.group || ''}`)
        if (g.binding) lines.push(`    binding: ${g.binding}`)
        if (g.scope) lines.push(`    scope: ${g.scope}`)
        if (g.pool) lines.push(`    pool: ${g.pool}`)
        if (g.principal_group) lines.push(`    principal_group: ${g.principal_group}`)
      } else {
        lines.push(`    group: ${g.group || ''}`)
        if (g.role) lines.push(`    role: ${g.role}`)
      }
    }
  }
  return lines.join('\n')
}

/** Serialize a single grant item as a YAML list entry for "Copy as YAML". */
export function serializeGrantYaml(g: BaselineGrant): string {
  const full = serializeBaselineYaml('baseline', '', [g])
  const idx = full.indexOf('grant:\n')
  return idx >= 0 ? full.slice(idx + 'grant:\n'.length) : ''
}

export type ParsedBaselineYaml =
  | { ok: true; id: string; whenExpr: string; grants: BaselineGrant[] }
  | { ok: false; error: string }

const ALLOWED_GRANT_FIELDS = new Set([
  'app',
  'group',
  'path',
  'binding',
  'scope',
  'role',
  'pool',
  'principal_group',
])

/**
 * Parse a single baseline YAML block (`id`, `when`, `grant`) or a bare list of
 * `- app:` grant items. Rejects `status ==` in `when` with guidance.
 */
export function parseBaselineYaml(
  text: string,
  fallbackId: string,
  fallbackWhen: string,
  knownApps: string[],
): ParsedBaselineYaml {
  const rawLines = text.replace(/\r\n/g, '\n').split('\n')
  let id = fallbackId
  let whenExpr = fallbackWhen
  let inGrant = false
  let sawGrant = false
  const grants: BaselineGrant[] = []
  let cur: Record<string, string> | null = null

  const first = rawLines.find((l) => l.trim() && !l.trim().startsWith('#')) ?? ''
  if (first.trim().startsWith('- app:')) {
    inGrant = true
    sawGrant = true
  }

  for (let i = 0; i < rawLines.length; i++) {
    const ln = i + 1
    const trimmed = rawLines[i].trim()
    if (!trimmed || trimmed.startsWith('#') || trimmed === 'baselines:') continue

    const idMatch = trimmed.match(/^(?:-\s+)?id:\s*(.+)$/)
    if (idMatch && !inGrant) {
      id = idMatch[1].trim().replace(/^['"]|['"]$/g, '').toLowerCase()
      continue
    }

    const whenMatch = trimmed.match(/^when:\s*(.+)$/)
    if (whenMatch && !inGrant) {
      let w = whenMatch[1].trim()
      if ((w.startsWith("'") && w.endsWith("'")) || (w.startsWith('"') && w.endsWith('"'))) {
        w = w.slice(1, -1)
      }
      if (/\bstatus\s*(?:==|!=|\bin\b)/i.test(w)) {
        return {
          ok: false,
          error: `Line ${ln}: omit status from "when" — Muster splits Active and Leaver tests automatically.`,
        }
      }
      whenExpr = w
      continue
    }

    if (/^grant:\s*\[\s*\]$/.test(trimmed)) {
      inGrant = true
      sawGrant = true
      grants.length = 0
      continue
    }
    if (/^grant:\s*$/.test(trimmed)) {
      inGrant = true
      sawGrant = true
      continue
    }

    if (inGrant) {
      const startMatch = trimmed.match(/^-\s+([a-zA-Z_]+):\s*(.*)$/)
      if (startMatch) {
        if (cur) grants.push(toGrant(cur))
        const key = startMatch[1]
        if (!ALLOWED_GRANT_FIELDS.has(key)) {
          return { ok: false, error: `Line ${ln}: unsupported grant field "${key}".` }
        }
        cur = { app: 'workspace', group: '' }
        cur[key] = startMatch[2].trim().replace(/^['"]|['"]$/g, '')
        continue
      }
      const kvMatch = trimmed.match(/^([a-zA-Z_]+):\s*(.*)$/)
      if (kvMatch && cur) {
        const key = kvMatch[1]
        if (!ALLOWED_GRANT_FIELDS.has(key)) {
          return { ok: false, error: `Line ${ln}: unsupported grant field "${key}".` }
        }
        cur[key] = kvMatch[2].trim().replace(/^['"]|['"]$/g, '')
        continue
      }
      return { ok: false, error: `Line ${ln}: invalid grant item syntax "${trimmed}".` }
    }

    return { ok: false, error: `Line ${ln}: baseline allows only id, when, and grant (found "${trimmed}").` }
  }

  if (cur) grants.push(toGrant(cur))
  if (!sawGrant) {
    return { ok: false, error: 'Missing "grant:" key. Paste a full baseline block or a list starting with "- app:".' }
  }

  const validApps = new Set(['workspace', 'gcp', 'slack', 'github', ...knownApps])
  for (let i = 0; i < grants.length; i++) {
    const g = grants[i]
    if (!validApps.has(g.app)) {
      return {
        ok: false,
        error: `Access ${i + 1}: unknown app "${g.app}". Use workspace, gcp, slack, or github.`,
      }
    }
    if (g.app === 'gcp' && g.path && !['auto', 'group', 'federation'].includes(g.path)) {
      return { ok: false, error: `Access ${i + 1}: path must be "group", "federation", or "auto".` }
    }
    if (g.app === 'gcp' && !g.path) g.path = 'group'
    if (g.app !== 'gcp' && !g.role) g.role = 'member'
  }

  return { ok: true, id, whenExpr, grants }
}

function toGrant(raw: Record<string, string>): BaselineGrant {
  const g: BaselineGrant = { app: raw.app || 'workspace', group: raw.group || '' }
  if (raw.role) g.role = raw.role
  if (raw.path) g.path = raw.path
  if (raw.binding) g.binding = raw.binding
  if (raw.scope) g.scope = raw.scope
  if (raw.pool) g.pool = raw.pool
  if (raw.principal_group) g.principal_group = raw.principal_group
  return g
}

export function grantKey(g: BaselineGrant): string {
  return g.app === 'gcp'
    ? `${g.app}|${g.path || 'group'}|${(g.group || '').trim()}|${g.binding || ''}|${g.scope || ''}|${g.pool || ''}`
    : `${g.app}|${(g.group || '').trim()}|${g.role || 'member'}`
}

export function grantSummary(g: {
  app: string
  group: string
  role?: string
  path?: string
  binding?: string
  pool?: string
}): string {
  if (g.app === 'gcp') {
    const pathLabel =
      g.path === 'federation'
        ? g.pool
          ? `federation · ${g.pool}`
          : 'federation'
        : g.path === 'auto'
          ? 'auto'
          : 'Google group'
    return `${g.group || '(group)'} · ${g.binding || '(IAM role)'} (${pathLabel})`
  }
  return `${g.group || '(group)'} · ${g.role || 'member'}`
}

export function impactCountText(n: number): string {
  return `${n} ${n === 1 ? 'user' : 'users'} impacted`
}
