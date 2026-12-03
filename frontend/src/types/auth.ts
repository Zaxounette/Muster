export interface AuthConfig {
  version: string
  auth_mode: 'legacy' | 'team'
  tenant: string
  tenant_name?: string
  local_login: boolean
  users: number
  setup_required: boolean
  static_tokens: boolean
}

export interface AccountUser {
  id: string | null
  email: string
  name: string
  role: string
  source: string
  last_login_at: string | null
}

export interface Me {
  authenticated: boolean
  kind: 'session' | 'pat' | 'static' | 'anonymous'
  user: AccountUser
  tenant: string
  tenant_name?: string
  role: string
  permissions: string[]
  session_id: string | null
  auth_mode: 'legacy' | 'team'
  roles: string[]
}

export interface AccountSession {
  id: string
  created_at: string
  last_seen_at: string
  expires_at: string
  user_agent: string
  ip: string
  current: boolean
}

export interface ApiTokenCreator {
  id: string | null
  name: string
  email: string
  status: 'active' | 'disabled' | 'removed' | 'system'
}

export interface ApiToken {
  id: string
  name: string
  prefix: string
  role: string
  created_by: ApiTokenCreator
  created_at: string
  last_used_at: string | null
  expires_at: string | null
  revoked: boolean
}

export interface ApiTokensResponse {
  tokens: ApiToken[]
  roles: string[]
}

export interface AuditEvent {
  id: string
  actor_id: string | null
  actor_email: string
  action: string
  target_type: string | null
  target_id: string | null
  detail: Record<string, unknown>
  ip: string
  user_agent: string
  created_at: string
}


export interface AssigneeOption {
  value: string
  label: string
  kind: 'person' | 'team' | 'recent'
}

/** Users and roles (user decision, 2026-11-15). */
export interface ManagedUser {
  id: string
  email: string
  name: string
  role: string
  role_source: 'idp' | 'admin' | 'default'
  sign_in: 'sso' | 'local'
  /** False: an invited SSO person who has not signed in yet. */
  linked: boolean
  disabled: boolean
  created_at: string | null
  last_login_at: string | null
  sessions: number
  is_me: boolean
}

export interface UsersResponse {
  users: ManagedUser[]
  roles: string[]
  /** Roles this person may give: only roles whose permissions they hold. */
  assignable: string[]
  auth_mode: 'legacy' | 'team'
  can_write: boolean
}
