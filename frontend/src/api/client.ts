const TOKEN_KEY = 'muster_token'
const BASE = import.meta.env.VITE_API_BASE ?? '/api/v1'

/** Fired when the API rejects the stored token, so the shell can show the gate. */
export const UNAUTHORIZED_EVENT = 'muster:unauthorized'

export class ApiError extends Error {
  status: number
  detail: string
  /** A structured error detail, when the API sent one (for example a failed test read). */
  data?: unknown

  constructor(status: number, detail: string, data?: unknown) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.data = data
  }
}

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token)
  else sessionStorage.removeItem(TOKEN_KEY)
}

/** Read a non-HttpOnly cookie, used for the double-submit CSRF token. */
function cookie(name: string): string | null {
  const prefix = `${name}=`
  for (const part of document.cookie.split('; ')) {
    if (part.startsWith(prefix)) {
      return decodeURIComponent(part.slice(prefix.length))
    }
  }
  return null
}

export function isAbortError(error: unknown): boolean {
  return (error instanceof DOMException || error instanceof Error) && error.name === 'AbortError'
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  if (error instanceof Error) return error.message
  return 'Request failed'
}

function formatDetail(raw: unknown, status: number): string {
  if (typeof raw === 'string') return raw
  if (Array.isArray(raw)) {
    const parts = raw
      .map((item) => {
        if (typeof item === 'string') return item
        if (item && typeof item === 'object') {
          const rec = item as { loc?: unknown; msg?: unknown; message?: unknown }
          const msg =
            typeof rec.msg === 'string'
              ? rec.msg
              : typeof rec.message === 'string'
                ? rec.message
                : null
          if (msg) {
            const loc = Array.isArray(rec.loc)
              ? rec.loc
                  .filter((segment) => segment !== 'body' && segment !== 'query' && segment !== 'path')
                  .map(String)
                  .join('.')
              : ''
            return loc ? `${loc}: ${msg}` : msg
          }
        }
        return null
      })
      .filter((s): s is string => Boolean(s))
    if (parts.length > 0) return parts.join('; ')
  }
  if (raw && typeof raw === 'object' && 'message' in raw) {
    return String((raw as { message: unknown }).message)
  }
  if (raw !== null && raw !== undefined) {
    if (typeof raw === 'object') {
      try {
        return JSON.stringify(raw)
      } catch {
        return `Request failed (${status})`
      }
    }
    return String(raw)
  }
  return `Request failed (${status})`
}

interface RequestOptions {
  /** Login and /me handle their own 401 so the gate does not double-report. */
  silentUnauthorized?: boolean
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  options: RequestOptions = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const method = (init.method ?? 'GET').toUpperCase()
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = cookie('muster_csrf')
    if (csrf && !headers.has('X-CSRF-Token')) headers.set('X-CSRF-Token', csrf)
    // A label for audit records (for example "published in the product"); never a credential.
    headers.set('X-BW-Client', 'dashboard')
  }

  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers,
      credentials: 'include',
    })
  } catch (err) {
    if (isAbortError(err) || init.signal?.aborted) throw err
    throw new ApiError(0, 'Cannot reach the API. Is the backend running?')
  }

  if (response.status === 401) {
    const hadToken = getToken() !== null
    if (hadToken) setToken(null)
    if (!options.silentUnauthorized) {
      window.dispatchEvent(
        new CustomEvent(UNAUTHORIZED_EVENT, { detail: { hadToken } }),
      )
    }
    throw new ApiError(401, 'Unauthorized. Sign in to continue.')
  }

  const text = await response.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = text
    }
  }

  if (!response.ok) {
    const raw = typeof body === 'object' && body !== null && 'detail' in body ? (body as { detail: unknown }).detail : null
    const detail = formatDetail(raw, response.status)
    throw new ApiError(response.status, detail, raw ?? undefined)
  }

  return body as T
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  const value = search.toString()
  return value ? `?${value}` : ''
}

export interface DownloadResult {
  filename: string
  sha256: string | null
  bytes: number
}

/**
 * Fetch a file with the same credentials as the API, then save it. A plain
 * link cannot send a bearer token, so the browser download starts from a blob.
 */
async function download(path: string, fallbackName: string): Promise<DownloadResult> {
  const headers = new Headers()
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, { headers, credentials: 'include' })
  } catch {
    throw new ApiError(0, 'The API is not available. Make sure that the backend runs.')
  }
  if (response.status === 401) {
    const hadToken = getToken() !== null
    if (hadToken) setToken(null)
    window.dispatchEvent(
      new CustomEvent(UNAUTHORIZED_EVENT, { detail: { hadToken } }),
    )
    throw new ApiError(401, 'Unauthorized. Sign in to continue.')
  }
  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (body.detail !== undefined) detail = formatDetail(body.detail, response.status)
    } catch {
      // Keep the status-based message.
    }
    throw new ApiError(response.status, detail)
  }
  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename="([^"]+)"/.exec(disposition)
  const filename = match?.[1] ?? fallbackName
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  return { filename, sha256: response.headers.get('X-Content-SHA256'), bytes: blob.size }
}

export { errorMessage, query, request, download }
