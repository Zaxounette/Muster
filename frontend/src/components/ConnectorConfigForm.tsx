import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Checkbox, CheckboxIndicator } from '@ui-sdk/react/checkbox'
import { Input } from '@ui-sdk/react/input'
import { ApiError, api, errorMessage } from '../api'
import { formatDateTime } from '../format'
import type { Connector, ConnectorConfigField, ConnectorSaveRequest, ConnectorTest } from '../types'
import { SelectFilter } from './SelectFilter'
import { label } from '../labels'

type SecretMode = 'keep' | 'value' | 'ref' | 'clear'

const SECRET_FILE_PICKERS: Record<string, { label: string; accept: string; kind: 'json' | 'pem' }> = {
  google_service_account_json: {
    label: 'Choose JSON key file…',
    accept: '.json,application/json',
    kind: 'json',
  },
  okta_private_key: {
    label: 'Choose PEM key file…',
    accept: '.pem,.key',
    kind: 'pem',
  },
}

interface ConnectorConfigFormProps {
  connector: Connector
  keyConfigured: boolean
  fileRefsEnabled: boolean
  blockedByIdp?: { id: string; label: string } | null
  onSaved: (connector: Connector, text: string) => void
  onError: (text: string) => void
}

function secretState(field: ConnectorConfigField): string {
  const state = field.secret_state
  if (state?.kind === 'encrypted') {
    return `Encrypted in the database · set ${formatDateTime(state.set_at)}${state.set_by ? ` by ${state.set_by}` : ''}`
  }
  if (state?.kind === 'ref') return `Reference ${state.ref} · set ${formatDateTime(state.set_at)}`
  if (field.origin === 'environment') return `Set in the server environment (${field.env})`
  return 'Not set'
}

function TestResult({ test }: { test: ConnectorTest & { status: string } }) {
  return (
    <div className={`config-test ${test.status}`}>
      <strong>Test read: {label('check', test.status).toLowerCase()}</strong>
      <ul>
        {test.checks.map((check) => (
          <li key={check.name}>
            <span className={`pill ${check.state === 'ok' ? 'ok' : check.state === 'error' ? 'bad' : 'neutral'}`}>
              {label('check', check.state)}
            </span>
            {check.name}: {check.detail}
          </li>
        ))}
      </ul>
      {test.missing_scopes.length > 0 && (
        <p className="warn-text">Missing scopes: {test.missing_scopes.join(', ')}</p>
      )}
    </div>
  )
}

/**
 * Change a connector's config in the dashboard. Secrets are write-only: the
 * page shows only how and when each one was set. A save tests the connector
 * first; a failed credential check stops the save unless the admin saves anyway.
 */
export function ConnectorConfigForm({
  connector,
  keyConfigured,
  fileRefsEnabled,
  blockedByIdp = null,
  onSaved,
  onError,
}: ConnectorConfigFormProps) {
  // M14: the mapping setting has its own section (one line per tool).
  const fields = connector.config.fields.filter((f) => f.name !== connector.mapping?.setting)
  const [enabled, setEnabled] = useState(connector.enabled)
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.filter((f) => !f.secret).map((f) => [f.name, f.origin === 'database' ? (f.value ?? '') : ''])),
  )
  const [modes, setModes] = useState<Record<string, SecretMode>>(() =>
    Object.fromEntries(fields.filter((f) => f.secret).map((f) => [f.name, 'keep' as SecretMode])),
  )
  const [inputs, setInputs] = useState<Record<string, string>>({})
  const [fileStatus, setFileStatus] = useState<Record<string, { ok: boolean; text: string }>>({})
  const fileRefs = useRef<Record<string, HTMLInputElement | null>>({})
  const [test, setTest] = useState<(ConnectorTest & { status: string }) | null>(null)
  const [failed, setFailed] = useState(false)
  const [pending, setPending] = useState(false)
  const [warnings, setWarnings] = useState<string[]>([])

  const handleSecretFile = async (fieldName: string, kind: 'json' | 'pem', file: File | undefined) => {
    if (!file) return
    const text = await file.text()
    if (!text.trim()) {
      setFileStatus((s) => ({ ...s, [fieldName]: { ok: false, text: `${file.name}: file is empty.` } }))
      return
    }
    if (kind === 'json') {
      try {
        const parsed = JSON.parse(text) as unknown
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setFileStatus((s) => ({ ...s, [fieldName]: { ok: false, text: `${file.name}: invalid JSON key file.` } }))
          return
        }
        const email =
          'client_email' in parsed && typeof parsed.client_email === 'string' ? parsed.client_email.trim() : ''
        setFileStatus((s) => ({
          ...s,
          [fieldName]: { ok: true, text: email ? `✓ ${file.name} (${email})` : `✓ ${file.name}` },
        }))
      } catch {
        setFileStatus((s) => ({ ...s, [fieldName]: { ok: false, text: `${file.name}: invalid JSON file.` } }))
        return
      }
    } else {
      setFileStatus((s) => ({ ...s, [fieldName]: { ok: true, text: `✓ ${file.name}` } }))
    }
    setModes((m) => ({ ...m, [fieldName]: 'value' }))
    setInputs((i) => ({ ...i, [fieldName]: text }))
  }

  const body = (extra: Partial<ConnectorSaveRequest>): ConnectorSaveRequest => {
    const secrets: ConnectorSaveRequest['secrets'] = {}
    for (const field of fields.filter((f) => f.secret)) {
      const mode = modes[field.name]
      const input = (inputs[field.name] ?? '').trim()
      if (mode === 'value' && input) secrets[field.name] = { value: input }
      if (mode === 'ref' && input) secrets[field.name] = { ref: input }
      if (mode === 'clear') secrets[field.name] = { clear: true }
    }
    const plain: Record<string, string> = {}
    for (const field of fields.filter((f) => !f.secret)) {
      const before = field.origin === 'database' ? (field.value ?? '') : ''
      if ((values[field.name] ?? '') !== before) plain[field.name] = values[field.name] ?? ''
    }
    return { enabled, values: plain, secrets, ...extra }
  }

  const send = async (extra: Partial<ConnectorSaveRequest>) => {
    setPending(true)
    try {
      const result = await api.saveConnectorConfig(connector.id, body(extra))
      setTest(result.test ?? null)
      setFailed(false)
      setWarnings(result.warnings ?? [])
      if (result.saved && result.connector) {
        setInputs({})
        setFileStatus({})
        onSaved(
          result.connector,
          result.changes.length
            ? `${connector.label}: saved (${result.changes.join(', ')}). Active on the next run.`
            : `${connector.label}: no changes.`,
        )
      }
    } catch (err) {
      const data = err instanceof ApiError ? (err.data as { test?: ConnectorTest & { status: string } } | undefined) : undefined
      if (data?.test) {
        setTest(data.test)
        setFailed(true)
      } else {
        onError(errorMessage(err))
      }
    } finally {
      setPending(false)
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void send({})
  }

  const enableBlocked = Boolean(blockedByIdp && !connector.enabled)

  return (
    <form className="config-form" onSubmit={submit}>
      <label className="config-enable">
        <Checkbox
          checked={enabled}
          disabled={enableBlocked}
          onCheckedChange={(next) => setEnabled(next === true)}
          className="checkbox"
        >
          <CheckboxIndicator className="checkbox-indicator">✓</CheckboxIndicator>
        </Checkbox>
        Enabled
      </label>
      {enableBlocked && blockedByIdp && (
        <p className="hint">
          Muster Team required for multiple IdPs — disable {blockedByIdp.label} to switch.
        </p>
      )}
      {!keyConfigured && (
        <p className="hint">
          <code>MUSTER_SECRET_KEY</code> is not set, so pasted secrets cannot be stored. Use an environment variable
          {fileRefsEnabled ? ' or file' : ''} reference instead.
        </p>
      )}

      {fields.length === 0 && <p className="muted">No settings required.</p>}
      {fields.map((field) =>
        field.secret ? (
          <div key={field.name} className="config-field">
            <span className="config-label">
              <strong>{field.label ?? field.env}</strong>{' '}
              <span className="muted">
                <code>{field.env}</code> · secret{field.required ? ' · required' : ' · optional'}
              </span>
            </span>
            <span className="hint">{secretState(field)}</span>
            {SECRET_FILE_PICKERS[field.name] && (
              <div className="config-file-row">
                <input
                  ref={(el) => {
                    fileRefs.current[field.name] = el
                  }}
                  type="file"
                  hidden
                  accept={SECRET_FILE_PICKERS[field.name].accept}
                  disabled={!keyConfigured}
                  aria-label={SECRET_FILE_PICKERS[field.name].label}
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    void handleSecretFile(field.name, SECRET_FILE_PICKERS[field.name].kind, file)
                    e.target.value = ''
                  }}
                />
                <button
                  type="button"
                  className="btn small"
                  disabled={!keyConfigured}
                  onClick={() => fileRefs.current[field.name]?.click()}
                >
                  {SECRET_FILE_PICKERS[field.name].label}
                </button>
                {fileStatus[field.name] ? (
                  <span className={fileStatus[field.name].ok ? 'config-file-ok' : 'config-file-err'}>
                    {fileStatus[field.name].text}
                  </span>
                ) : (
                  !keyConfigured && <span className="hint">Set MUSTER_SECRET_KEY to upload a key file</span>
                )}
              </div>
            )}
            <SelectFilter
              label="Change"
              value={modes[field.name]}
              options={[
                { value: 'keep', label: 'Keep' },
                ...(keyConfigured ? [{ value: 'value', label: 'Paste a new value' }] : []),
                { value: 'ref', label: 'Use a reference' },
                ...(field.origin === 'database' ? [{ value: 'clear', label: 'Remove from the database' }] : []),
              ]}
              onChange={(next) => setModes((m) => ({ ...m, [field.name]: next as SecretMode }))}
            />
            {(modes[field.name] === 'value' || modes[field.name] === 'ref') && (
              <Input
                className="field"
                type={modes[field.name] === 'value' ? 'password' : 'text'}
                autoComplete="off"
                aria-label={`${field.label ?? field.env} ${modes[field.name] === 'value' ? 'value' : 'reference'}`}
                placeholder={
                  modes[field.name] === 'value'
                    ? 'Encrypted on save — cannot be viewed again'
                    : fileRefsEnabled
                      ? 'env:MUSTER_CONNECTOR_NAME or file:/path'
                      : 'env:MUSTER_CONNECTOR_NAME'
                }
                value={inputs[field.name] ?? ''}
                onValueChange={(next) => setInputs((i) => ({ ...i, [field.name]: next }))}
              />
            )}
          </div>
        ) : (
          <div key={field.name} className="config-field">
            <span className="config-label">
              <strong>{field.label ?? field.env}</strong>{' '}
              <span className="muted">
                <code>{field.env}</code> · {field.required ? 'required' : 'optional'}
              </span>
            </span>
            {field.origin === 'environment' && (
              <span className="hint">Set via environment: {field.value}. Entering a value here overrides it.</span>
            )}
            <Input
              className="field"
              aria-label={field.label ?? field.env}
              value={values[field.name] ?? ''}
              onValueChange={(next) => setValues((v) => ({ ...v, [field.name]: next }))}
            />
          </div>
        ),
      )}

      {test && <TestResult test={test} />}
      {warnings.length > 0 && (
        <ul className="config-warnings">
          {warnings.map((w) => (
            <li key={w} className="warn-text">
              {w}
            </li>
          ))}
        </ul>
      )}

      <div className="config-actions">
        <button type="button" className="btn" disabled={pending || !enabled} onClick={() => void send({ dry_run: true })}>
          Test
        </button>
        {failed ? (
          <button type="button" className="btn danger" disabled={pending} onClick={() => void send({ force: true })}>
            Save anyway
          </button>
        ) : (
          <button type="submit" className="btn primary" disabled={pending}>
            {pending ? 'Testing…' : 'Test and save'}
          </button>
        )}
      </div>
      <p className="hint">
        {connector.config.source === 'database'
          ? `Saved in dashboard${connector.config.updated_by ? ` by ${connector.config.updated_by}` : ''}${
              connector.config.updated_at ? ` · ${formatDateTime(connector.config.updated_at)}` : ''
            }. Unset fields fall back to server environment.`
          : 'Configured via server environment. Saving moves configuration to the dashboard.'}
      </p>
    </form>
  )
}
