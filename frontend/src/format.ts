// All product text is ASD-STE100 English, so times are English in every
// browser. The time zone stays the viewer's. Numeric phrases ("1 day ago")
// are simpler than idioms ("yesterday").
export const UI_LOCALE = 'en-US'

const dateTime = new Intl.DateTimeFormat(UI_LOCALE, {
  dateStyle: 'medium',
  timeStyle: 'short',
})

const dateOnly = new Intl.DateTimeFormat(UI_LOCALE, { dateStyle: 'medium' })

const relative = new Intl.RelativeTimeFormat(UI_LOCALE, { numeric: 'always' })

/**
 * API datetimes are naive UTC. Append Z before handing them to the browser so a
 * local timezone does not shift every timestamp.
 */
export function parseUtc(value: string | null | undefined): Date | null {
  if (!value) return null
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value)
  const date = new Date(hasZone ? value : `${value}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parseUtc(value)
  return date ? dateTime.format(date) : '—'
}

export function formatDate(value: string | null | undefined): string {
  const date = parseUtc(value)
  return date ? dateOnly.format(date) : '—'
}

export function formatRelative(value: string | null | undefined): string {
  const date = parseUtc(value)
  if (!date) return '—'
  const diff = (date.getTime() - Date.now()) / 1000
  const abs = Math.abs(diff)
  if (abs < 45) return 'just now'
  if (abs < 3600) return relative.format(Math.round(diff / 60), 'minute')
  if (abs < 86_400) return relative.format(Math.round(diff / 3600), 'hour')
  if (abs < 2_592_000) return relative.format(Math.round(diff / 86_400), 'day')
  if (abs < 31_536_000) return relative.format(Math.round(diff / 2_592_000), 'month')
  return relative.format(Math.round(diff / 31_536_000), 'year')
}

export function formatAge(minutes: number | null | undefined): string {
  if (minutes == null) return '—'
  if (minutes < 60) return `${Math.max(1, Math.round(minutes))}m`
  if (minutes < 1440) {
    const hours = Math.floor(minutes / 60)
    const rest = Math.round(minutes % 60)
    return rest ? `${hours}h ${rest}m` : `${hours}h`
  }
  const days = Math.floor(minutes / 1440)
  const hours = Math.floor((minutes % 1440) / 60)
  return hours ? `${days}d ${hours}h` : `${days}d`
}

/**
 * Format a grace period duration in minutes.
 * Zero renders strictly as 'Immediate' (never '0h', 'Immediate (0h)', or '(0m)').
 */
export function formatGraceDuration(minutes: number | null | undefined): string {
  if (minutes == null) return '—'
  const rounded = Math.round(minutes)
  if (rounded <= 0) return 'Immediate'
  if (rounded < 60) return `${rounded}m`
  const hours = Math.floor(rounded / 60)
  const rest = rounded % 60
  return rest > 0 ? `${hours}h ${rest}m` : `${hours}h`
}

/** Long-form grace period duration for detail headings ('4 hours', '45 minutes', 'Immediate'). */
export function formatGraceDurationLong(minutes: number | null | undefined): string {
  if (minutes == null) return '—'
  const rounded = Math.round(minutes)
  if (rounded <= 0) return 'Immediate'
  if (rounded < 60) return `${rounded} ${rounded === 1 ? 'minute' : 'minutes'}`
  const hours = Math.floor(rounded / 60)
  const rest = rounded % 60
  if (rest === 0) return `${hours} ${hours === 1 ? 'hour' : 'hours'}`
  return `${hours}h ${rest}m`
}

export function titleCase(value: string): string {
  return value
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase())
}

export function percent(part: number, total: number): string {
  if (!total) return '—'
  // No decimals, everywhere (design critique).
  return `${Math.round((100 * part) / total)}%`
}

/**
 * #41: the key a search box compares. Case and accents do not count ("jose"
 * finds "José", NFC and NFD forms match). Platform String.normalize only.
 */
export function searchKey(text: string): string {
  return text.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  if (parts.length === 0) return '?'
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** Human-readable workspace name: never displays a raw internal tenant UUID. */
export function formatTenantName(tenant: string | null | undefined, tenantName?: string | null): string {
  const explicit = tenantName?.trim()
  if (explicit && !UUID_RE.test(explicit)) return explicit
  const raw = tenant?.trim()
  if (!raw || UUID_RE.test(raw)) return 'Default workspace'
  return raw
}

/** Format a permanent numeric Test ID (`1..999999`) as `001` or `DDD-DDD` (ASCII hyphen). */
export function formatTestId(n: number): string {
  if (!Number.isInteger(n) || n < 1 || n > 999999) {
    throw new RangeError(`Test ID must be an integer in 1..999999, got ${n}`)
  }
  const padded = String(n).padStart(6, '0')
  return n < 1000 ? padded.slice(3) : `${padded.slice(0, 3)}-${padded.slice(3)}`
}
