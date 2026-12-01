import { useEffect, useState } from 'react'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@ui-sdk/react/select'
import { api, errorMessage } from '../api'
import type { Connector, ConnectorMapping } from '../types'

// M14: which vendor object serves each tool (Okta: which app pushes groups to
// each tool). One line per tool a baseline grants; one Save. The save is the
// config save, so the test read runs and reads each chosen app.

const NONE = '__none__'

interface PushMappingProps {
  connector: Connector
  canWrite: boolean
  onSaved: (connector: Connector, text: string) => void
  onError: (text: string) => void
}

function pairs(choice: Record<string, string>): string {
  return Object.entries(choice)
    .filter(([, id]) => id && id !== NONE)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([tool, id]) => `${tool}=${id}`)
    .join(',')
}

export function PushMapping({ connector, canWrite, onSaved, onError }: PushMappingProps) {
  const [data, setData] = useState<ConnectorMapping | null>(null)
  const [choice, setChoice] = useState<Record<string, string>>({})
  const [pending, setPending] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .connectorMapping(connector.id)
      .then((body) => {
        if (cancelled) return
        setData(body)
        setChoice(Object.fromEntries(body.tools.map((t) => [t.app, t.current ?? NONE])))
      })
      .catch((err) => {
        if (!cancelled) setLoadError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [connector.id, connector.config.updated_at])

  if (loadError) return <p className="hint">{loadError}</p>
  if (!data) return <p className="hint">Loading apps…</p>

  const saved = pairs(Object.fromEntries(data.tools.map((t) => [t.app, t.current ?? NONE])))
  const changed = pairs(choice) !== saved
  const labelOf = (id: string) => data.options.find((o) => o.id === id)?.label ?? id

  const save = async () => {
    setPending(true)
    try {
      const result = await api.saveConnectorConfig(connector.id, {
        enabled: connector.enabled,
        values: { [data.setting]: pairs(choice) },
        secrets: {},
      })
      if (result.saved && result.connector) {
        onSaved(result.connector, `${connector.label}: the Group Push apps are saved. The test read checked each one.`)
      }
    } catch (err) {
      onError(errorMessage(err))
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="push-mapping" aria-labelledby={`mapping-${connector.id}`}>
      <h4 id={`mapping-${connector.id}`}>{data.title}</h4>
      <p className="hint">{data.help}</p>
      {data.error && <p className="hint warn-text">{data.error}</p>}
      {data.tools.length === 0 ? (
        <p className="hint">No baseline gives access in a tool that this connection pushes to.</p>
      ) : (
        <ul className="mapping-list">
          {data.tools.map((tool) => {
            const value = choice[tool.app] ?? NONE
            const options = [
              { id: NONE, text: 'Not pushed by this connection' },
              ...data.options.map((o) => ({
                id: o.id,
                text: `${o.label}${o.id === tool.proposed ? ' (proposed)' : ''} · ${o.hint}`,
              })),
            ]
            // A saved id that the connection cannot list now still shows.
            if (value !== NONE && !data.options.some((o) => o.id === value)) {
              options.push({ id: value, text: `${value} (not found now)` })
            }
            const shown = options.find((o) => o.id === value)?.text ?? value
            return (
              <li key={tool.app} className="mapping-row">
                <span className="mapping-tool">{tool.label}</span>
                <Select
                  value={value}
                  disabled={!canWrite || pending}
                  onValueChange={(next) => {
                    if (next) setChoice((c) => ({ ...c, [tool.app]: String(next) }))
                  }}
                >
                  <SelectTrigger className="select-trigger mapping-select" aria-label={`Okta app for ${tool.label}: ${shown}`}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent className="select-content">
                    {options.map((o) => (
                      <SelectItem key={o.id} value={o.id} className="select-item">
                        {o.text}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {value === NONE && tool.proposed && canWrite && (
                  <button
                    type="button"
                    className="btn small ghost"
                    onClick={() => setChoice((c) => ({ ...c, [tool.app]: tool.proposed as string }))}
                  >
                    Use {labelOf(tool.proposed)}
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {canWrite && data.tools.length > 0 && (
        <button type="button" className="btn primary small" disabled={!changed || pending} onClick={() => void save()}>
          {pending ? 'Save in progress…' : 'Save the Group Push apps'}
        </button>
      )}
    </section>
  )
}
