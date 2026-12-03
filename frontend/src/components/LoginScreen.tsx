import { useEffect, useState } from 'react'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { BrandMark, Wordmark } from './BrandMark'
import type { FormEvent } from 'react'
import { api, errorMessage } from '../api'
import { formatTenantName } from '../format'
import { useTheme, type ThemePreference } from '../theme'
import type { AuthConfig } from '../types'

interface LoginScreenProps {
  error: string | null
  onAuthenticated: () => void
  onToken: (token: string) => void
}

export function LoginScreen({
  error,
  onAuthenticated,
  onToken,
}: LoginScreenProps) {
  const [config, setConfig] = useState<AuthConfig | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPw, setShowPw] = useState(false)
  const [token, setToken] = useState('')
  const [pending, setPending] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)
  const [theme, setTheme] = useTheme()

  useEffect(() => {
    let cancelled = false
    api
      .authConfig()
      .then((value) => {
        if (!cancelled) setConfig(value)
      })
      .catch((cause: unknown) => {
        if (!cancelled) setConfigError(errorMessage(cause))
      })
    return () => {
      cancelled = true
    }
  }, [])

  const submitPassword = async (event: FormEvent) => {
    event.preventDefault()
    setPending(true)
    setLocalError(null)
    try {
      await api.login(email.trim(), password)
      setPassword('')
      onAuthenticated()
    } catch (cause) {
      setLocalError(errorMessage(cause))
    } finally {
      setPending(false)
    }
  }

  const submitToken = (event: FormEvent) => {
    event.preventDefault()
    const value = token.trim()
    if (value) onToken(value)
  }

  const message = localError ?? configError ?? error
  const ssoConfig = config as
    | (AuthConfig & {
        oidc_enabled?: boolean
        sso_url?: string | null
        sso_label?: string | null
        providers?: Array<{ id?: string; name?: string; url?: string }>
      })
    | null
  const ssoProviders = ssoConfig?.providers?.filter((p) => p.url) ?? []
  const hasSingleSso = Boolean(ssoConfig && (ssoConfig.oidc_enabled || ssoConfig.sso_url) && ssoProviders.length === 0)
  const ssoHref = ssoConfig?.sso_url || '/api/v1/auth/oidc/login'
  const showSso = hasSingleSso || ssoProviders.length > 0

  return (
    <div className="gate">
      <div className="gate-card">
        <div className="brand">
          <BrandMark />
          <div className="brand-text">
            <h1>
              <Wordmark name="Muster" />
            </h1>
            <p>Sign in to Muster</p>
          </div>
        </div>

        {!config && !configError && (
          <p className="gate-copy">Loading sign-in methods…</p>
        )}

        {config?.setup_required && (
          <div className="gate-setup">
            <strong>No accounts exist yet.</strong>
            <p>
              Create the first administrator on the server. Then sign in with that email and password.
            </p>
            <code>
              python -m muster.admin create-user --email you@example.com
              --role tenant_admin
            </code>
          </div>
        )}

        {ssoProviders.map((provider) => (
          <a
            key={provider.id ?? provider.url}
            href={provider.url}
            className="btn primary gate-sso"
          >
            Sign in with {provider.name || 'SSO'}
          </a>
        ))}

        {hasSingleSso && (
          <a href={ssoHref} className="btn primary gate-sso">
            {ssoConfig?.sso_label || 'Sign in with SSO'}
          </a>
        )}

        {showSso && config?.local_login && <div className="gate-divider">or</div>}

        {config?.local_login && (
          <form className="gate-form" onSubmit={submitPassword}>
            <label className="form-row">
              <span>Email</span>
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                autoFocus
                autoComplete="username"
                spellCheck={false}
                placeholder="you@example.com"
              />
            </label>
            <label className="form-row">
              <span>Password</span>
              <div className="gate-pw-row">
                <input
                  type={showPw ? 'text' : 'password'}
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  autoComplete="current-password"
                  className="gate-pw-input"
                />
                <button type="button" className="btn small" onClick={() => setShowPw((v) => !v)}>
                  {showPw ? 'Hide' : 'Show'}
                </button>
              </div>
            </label>
            <button
              className="btn primary"
              type="submit"
              disabled={pending || !email.trim() || !password}
            >
              {pending ? 'Sign-in in progress…' : 'Sign in'}
            </button>
          </form>
        )}

        <details className="gate-token">
          <summary>Use an API token instead</summary>
          <p className="gate-copy">
            An operator configures static tokens in <code>MUSTER_API_TOKENS</code>. Only this browser tab keeps the value.
          </p>
          <form className="gate-form" onSubmit={submitToken}>
            <label className="form-row">
              <span>API token</span>
              <input
                type="password"
                value={token}
                onChange={(event) => setToken(event.target.value)}
                autoComplete="off"
                spellCheck={false}
                placeholder="Paste the bearer token"
              />
            </label>
            <button
              className="btn ghost"
              type="submit"
              disabled={!token.trim()}
            >
              Sign in with token
            </button>
          </form>
        </details>

        {message && <p className="form-error">{message}</p>}

        {config && (
          <p className="gate-help">
            {formatTenantName(config.tenant, config.tenant_name)}
          </p>
        )}

        <div className="gate-theme">
          <SegmentedControl
            aria-label="Theme"
            className="seg"
            value={theme}
            onValueChange={(next) => {
              if (next) setTheme(next as ThemePreference)
            }}
          >
            <SegmentedControlIndicator className="seg-indicator" />
            <SegmentedControlItem value="light" className="seg-item">Light</SegmentedControlItem>
            <SegmentedControlItem value="dark" className="seg-item">Dark</SegmentedControlItem>
            <SegmentedControlItem value="system" className="seg-item">Auto</SegmentedControlItem>
          </SegmentedControl>
        </div>
      </div>
    </div>
  )
}
