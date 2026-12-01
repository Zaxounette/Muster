import type {
  AccountSession,
  ApiToken,
  ApiTokensResponse,
  AuditEvent,
  AuthConfig,
  Capabilities,
  ManagedUser,
  Me,
  UsersResponse,
} from '../types'
import { query, request } from './client'

export const authApi = {
  capabilities: (signal?: AbortSignal) =>
    request<Capabilities>('/capabilities', { signal }, { silentUnauthorized: true }),

  authConfig: () =>
    request<AuthConfig>('/auth/config', {}, { silentUnauthorized: true }),

  login: (email: string, password: string) =>
    request<{
      user: Me['user']
      session_id: string
      csrf_token: string
    }>(
      '/auth/login',
      {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      },
      { silentUnauthorized: true },
    ),

  logout: () =>
    request<null>('/auth/logout', { method: 'POST' }, { silentUnauthorized: true }),

  me: () => request<Me>('/me', {}, { silentUnauthorized: true }),

  sessions: () =>
    request<{
      sessions: AccountSession[]
      idle_minutes: number
      absolute_minutes: number
    }>('/me/sessions'),

  revokeSession: (id: string) =>
    request<{ id: string; revoked: boolean }>(
      `/me/sessions/${encodeURIComponent(id)}/revoke`,
      { method: 'POST' },
    ),

  revokeAllSessions: (keepCurrent: boolean) =>
    request<{ revoked: number; kept_current: boolean }>(
      '/me/sessions/revoke-all',
      {
        method: 'POST',
        body: JSON.stringify({ keep_current: keepCurrent }),
      },
    ),

  apiTokens: () => request<ApiTokensResponse>('/tokens'),

  createApiToken: (body: {
    name: string
    role: string
    expires_in_days?: number | null
  }) =>
    request<{ token: ApiToken; secret: string }>('/tokens', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  rotateApiToken: (id: string, expires_in_days?: number | null) =>
    request<{ token: ApiToken; secret: string }>(
      `/tokens/${encodeURIComponent(id)}/rotate`,
      {
        method: 'POST',
        body: JSON.stringify(expires_in_days !== undefined ? { expires_in_days } : {}),
      },
    ),

  revokeApiToken: (id: string) =>
    request<{ id: string; revoked: boolean }>(
      `/tokens/${encodeURIComponent(id)}`,
      { method: 'DELETE' },
    ),

  users: () => request<UsersResponse>('/users'),
  changeUser: (id: string, body: { role?: string; disabled?: boolean }) =>
    request<ManagedUser>(`/users/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(body) }),
  endUserSessions: (id: string) =>
    request<{ revoked: number }>(`/users/${encodeURIComponent(id)}/sessions/revoke-all`, { method: 'POST' }),

  audit: (params: {
    action?: string
    actor?: string
    limit?: number
    offset?: number
  } = {}) =>
    request<{
      total: number
      limit: number
      offset: number
      events: AuditEvent[]
    }>(`/audit${query(params)}`),
}
