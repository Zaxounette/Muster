import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { api, errorMessage } from '../api'
import { useCapabilities } from '../capabilitiesContext'
import { connectorTests, isAttentionConnector, proven } from '../connectors'
import { appLabel } from '../labels'
import { toolForApp } from '../tools'
import type { Connector, ConnectorsResponse, SetupPlugin, SetupState, SetupStep } from '../types'
import { ConnectorLogo } from './ConnectorBits'
import { ConnectorDrawer } from './ConnectorDrawer'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

// The first-run setup checklist (design critique, Later 13, board 9). The
// choices come from the plugin registry: the core knows no vendors.

export type SetupTarget = 'connectors' | 'baselines'

interface SetupChecklistProps {
  data: SetupState
  version?: number
  testsTotal?: number | null
  /** settings:write — can change connectors and confirm the baselines. */
  canAdmin: boolean
  onOpen: (target: SetupTarget) => void
  onChanged: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

const TITLE: Record<SetupStep['key'], string> = {
  hris: 'Connect your HRIS',
  directory: 'Connect at least one identity provider',
  apps: 'Connect baseline applications',
  baselines: 'Review the baselines',
}

function isDirectoryConnector(c: Connector): boolean {
  return Boolean(c.provides_directory ?? c.provides.includes('directory'))
}

function Needs({ plugin }: { plugin: SetupPlugin }) {
  if (!plugin.needs.length && !plugin.optional.length) return null
  return (
    <p className="setup-needs">
      {plugin.needs.length > 0 && <>You need: {plugin.needs.join('; ')}. </>}
      {plugin.optional.length > 0 && <>Optional: {plugin.optional.join('; ')}.</>}
    </p>
  )
}

export function SetupChecklist({
  data,
  version = 0,
  testsTotal = null,
  canAdmin,
  onOpen,
  onChanged,
  onNotify,
}: SetupChecklistProps) {
  const { hasFeature } = useCapabilities()
  const [busy, setBusy] = useState(false)
  const [connectorsData, setConnectorsData] = useState<ConnectorsResponse | null>(null)
  const [peopleCount, setPeopleCount] = useState<number | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [drawerTestsOpen, setDrawerTestsOpen] = useState(false)
  const [testing, setTesting] = useState<string | null>(null)
  const [localReload, setLocalReload] = useState(0)

  useEffect(() => {
    let cancelled = false
    api
      .connectors()
      .then((res) => {
        if (!cancelled) setConnectorsData(res)
      })
      .catch(() => undefined)
    api
      .people()
      .then((res) => {
        if (!cancelled) setPeopleCount(res.people.length)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [version, localReload])

  const openConnector = useCallback(
    (id: string | null, testsOpen = false) => {
      if (id && (!connectorsData || connectorsData.connectors.some((c) => c.id === id))) {
        setSelectedId(id)
        setDrawerTestsOpen(testsOpen)
      } else {
        onOpen('connectors')
      }
    },
    [connectorsData, onOpen],
  )

  const runTest = useCallback(
    async (id: string) => {
      setTesting(id)
      try {
        const updated = await api.testConnector(id)
        setConnectorsData((current) =>
          current
            ? {
                ...current,
                connectors: current.connectors.map((c) => (c.id === id ? updated : c)),
              }
            : current,
        )
        const testStatus = updated.last_test?.status ?? 'unknown'
        onNotify(
          testStatus === 'ok' ? 'ok' : 'error',
          `${updated.label}: test read ${testStatus === 'ok' ? 'passed' : testStatus}`,
        )
        setLocalReload((n) => n + 1)
        onChanged()
      } catch (err) {
        onNotify('error', errorMessage(err))
      } finally {
        setTesting(null)
      }
    },
    [onNotify, onChanged],
  )

  const reqSteps = data.steps.filter((s) => s.necessary)
  const reqDone = reqSteps.filter((s) => s.done).length
  const pct = Math.round((100 * reqDone) / (reqSteps.length || 1))
  const step = (key: SetupStep['key']) => data.steps.find((s) => s.key === key) as SetupStep

  const allConnectors = connectorsData?.connectors ?? []
  const connectorById = new Map(allConnectors.map((c) => [c.id, c]))
  const enabledConnectors = allConnectors.filter((c) => c.enabled)
  const multiIdp = hasFeature('multi_idp')
  const activeIdp = !multiIdp ? (enabledConnectors.find(isDirectoryConnector) ?? null) : null
  const blockedIdpFor = (c: Connector) =>
    activeIdp && isDirectoryConnector(c) && activeIdp.id !== c.id
      ? { id: activeIdp.id, label: activeIdp.label }
      : null
  const selectedConnector = selectedId ? (connectorById.get(selectedId) ?? null) : null

  const fallbackTestsCount = enabledConnectors.reduce(
    (sum, c) => sum + connectorTests(c).length,
    0,
  )
  const availableTestsCount = testsTotal ?? fallbackTestsCount

  const reviewed = async () => {
    setBusy(true)
    try {
      await api.setupBaselinesReviewed()
      onNotify('ok', 'You confirmed the baselines.')
      onChanged()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const action = (
    text: string,
    target: SetupTarget,
    primary = false,
    connectorId?: string | null,
    testsOpen = false,
  ) =>
    canAdmin ? (
      <button
        type="button"
        className={`btn ${primary ? 'primary' : ''}`}
        onClick={() => (connectorId ? openConnector(connectorId, testsOpen) : onOpen(target))}
      >
        {text}
      </button>
    ) : (
      <span className="muted setup-ask">Ask an admin</span>
    )

  const hris = step('hris')
  const dir = step('directory')
  const apps = step('apps')
  const base = step('baselines')
  const visibleSteps = data.steps.filter((s) => s.key in TITLE)
  const firstOpen = visibleSteps.findIndex((s) => !s.done)

  const viewLink = (target: SetupTarget, connectorId?: string | null) => (
    <button
      type="button"
      className="btn ghost"
      onClick={() => (connectorId ? openConnector(connectorId, false) : onOpen(target))}
    >
      {connectorId ? 'Manage' : 'View'}
    </button>
  )

  const renderConnectorChips = (plugins: SetupPlugin[] | undefined, fallbackIds?: string[]) => {
    const items: { id: string; label: string; app?: string; enabled: boolean }[] = []
    const seen = new Set<string>()
    for (const p of plugins ?? []) {
      const live = connectorById.get(p.id)
      seen.add(p.id)
      items.push({
        id: p.id,
        label: live?.label ?? p.label,
        app: p.apps[0] ?? p.id,
        enabled: live ? live.enabled : Boolean(p.enabled),
      })
    }
    for (const idOrLabel of fallbackIds ?? []) {
      const live = allConnectors.find(
        (c) => c.id === idOrLabel || c.label.toLowerCase() === idOrLabel.toLowerCase(),
      )
      if (live && !seen.has(live.id)) {
        seen.add(live.id)
        items.push({
          id: live.id,
          label: live.label,
          app: live.apps[0] ?? live.id,
          enabled: live.enabled,
        })
      }
    }
    if (items.length === 0) return null

    return (
      <div className="setup-plugs">
        {items.map((item) => {
          const live = connectorById.get(item.id)
          const isAttn = live ? isAttentionConnector(live) : false
          const testsCount = live ? connectorTests(live).length : 0
          const { ok, total } = live ? proven(live) : { ok: 0, total: 0 }
          return (
            <button
              key={item.id}
              type="button"
              className={`plug-chip${item.enabled && !isAttn ? ' connected' : ''}`}
              onClick={() => openConnector(item.id, !item.enabled || isAttn)}
            >
              {live ? (
                <ConnectorLogo connector={live} size={16} />
              ) : (
                <ToolIcon tool={toolForApp(item.app ?? item.id)} size={16} />
              )}
              <span>{item.label}</span>
              {item.enabled ? (
                isAttn ? (
                  <StatusPill tone="bad" label="Needs attention" />
                ) : total > 0 ? (
                  <StatusPill tone="ok" label={`${ok}/${total} proven`} dot={false} />
                ) : (
                  <StatusPill tone="ok" label="Connected" dot={false} />
                )
              ) : testsCount > 0 ? (
                <span className="pill brand">+{testsCount} {testsCount === 1 ? 'test' : 'tests'}</span>
              ) : null}
            </button>
          )
        })}
      </div>
    )
  }

  const primaryDirId =
    (dir.choices ?? []).find((p) => !p.enabled)?.id ??
    (dir.choices ?? [])[0]?.id ??
    allConnectors.find(isDirectoryConnector)?.id ??
    null
  const primaryAppId =
    (apps.choices ?? []).find((p) => {
      const live = connectorById.get(p.id)
      return live ? !live.enabled || isAttentionConnector(live) : !p.enabled
    })?.id ??
    (apps.choices ?? [])[0]?.id ??
    null
  const primaryHrisId =
    (hris?.choices ?? []).find((p) => !p.enabled)?.id ??
    (hris?.choices ?? [])[0]?.id ??
    null

  const body: Record<SetupStep['key'], { text: ReactNode; extra?: ReactNode; act: ReactNode }> = {
    hris: {
      text: hris?.done
        ? 'Muster reads user attributes, group membership, and start, move and end dates from your HR system.'
        : 'Workday, SAP SuccessFactors, Rippling, BambooHR and others. Muster reads user attributes (such as department, title and manager), group membership, and start, move and end dates from your HR system. Without it, Muster uses the data in your identity provider.',
      extra: renderConnectorChips(hris?.choices, hris?.enabled),
      act: hris?.done
        ? viewLink('connectors', primaryHrisId)
        : action('Connect an HRIS', 'connectors', false, primaryHrisId, true),
    },
    directory: {
      text: dir.done
        ? `Muster reads users, groups, rules and pushes from ${dir.enabled?.join(', ')}. Read-only.`
        : 'Microsoft Entra ID, Okta, JumpCloud, Keycloak and others. Muster reads users, groups, rules and pushes from each identity provider that you connect.',
      extra: (
        <>
          {renderConnectorChips(dir.choices, dir.enabled)}
          {!dir.done && (dir.choices ?? []).map((p) => <Needs key={p.id} plugin={p} />)}
        </>
      ),
      act: dir.done
        ? viewLink('connectors', primaryDirId)
        : action(
            dir.choices?.length === 1 ? `Connect ${dir.choices[0].label}` : 'Connect identity provider',
            'connectors',
            true,
            primaryDirId,
            true,
          ),
    },
    apps: {
      text: apps.done
        ? `Each app that the baselines use has an active integration: ${(apps.apps_used ?? []).map(appLabel).join(', ')}.`
        : (apps.apps_missing ?? []).length
          ? `Each app proves that access arrived. Connect the apps that the baselines use: ${(apps.apps_missing ?? []).map(appLabel).join(', ')}.`
          : 'Each app proves that access arrived. Connect the apps that the baselines use.',
      extra: renderConnectorChips(apps.choices, apps.enabled),
      act: apps.done
        ? viewLink('connectors')
        : apps.blocked
          ? (
              <button type="button" className="btn" disabled aria-describedby="setup-after-1">
                After step 1
              </button>
            )
          : action('Connect applications', 'connectors', false, primaryAppId, true),
    },
    baselines: {
      text: (
        <>
          A baseline says who gets which access. Make sure that they agree with your rules.
          {base.reviewed_by && ` ${base.reviewed_by} confirmed them.`}
        </>
      ),
      act: (
        <span className="setup-acts">
          {!base.done && canAdmin && (
            <button type="button" className="btn" disabled={busy} onClick={() => void reviewed()}>
              Mark as reviewed
            </button>
          )}
          <button type="button" className={`btn ${base.done ? '' : 'primary'}`} onClick={() => onOpen('baselines')}>
            Open baselines
          </button>
        </span>
      ),
    },
  }

  return (
    <div className="setup">
      <div className="payoff-strip" aria-label="Setup summary">
        <div className="payoff-card">
          <div className="payoff-label">Required setup</div>
          <div className="payoff-val">
            {reqDone} of {reqSteps.length}
          </div>
          <div className="payoff-sub">{pct}% complete</div>
        </div>
        <div className="payoff-card">
          <div className="payoff-label">Available Tests</div>
          <div className="payoff-val payoff-val-brand">
            {availableTestsCount} {availableTestsCount === 1 ? 'test' : 'tests'}
          </div>
        </div>
        <div className="payoff-card">
          <div className="payoff-label">Directory footprint</div>
          <div className="payoff-val">
            {peopleCount === null ? '—' : `${peopleCount} ${peopleCount === 1 ? 'user' : 'users'}`}
          </div>
        </div>
      </div>

      <ol className="card setup-steps">
        {visibleSteps.map((s, i) => (
          <li
            key={s.key}
            className={`setup-step${s.done ? ' done' : ''}${!s.necessary ? ' optional' : ''}${i === firstOpen ? ' current' : ''}`}
          >
            <span className="setup-num" aria-hidden="true">
              {s.done ? '✓' : i + 1}
            </span>
            <div className="setup-body">
              <h2>
                <span className="sr-only">Step {i + 1}: </span>
                {TITLE[s.key]}
                {!s.necessary && <StatusPill tone="neutral" label="Optional" dot={false} />}
                {s.done && <StatusPill tone="ok" label="Done" />}
              </h2>
              <p>{body[s.key].text}</p>
              {body[s.key].extra}
              {s.key === 'apps' && apps.blocked && (
                <p className="sr-only" id="setup-after-1">
                  Connect the identity provider first.
                </p>
              )}
            </div>
            <div className="setup-act">{body[s.key].act}</div>
          </li>
        ))}
      </ol>

      <ConnectorDrawer
        connector={selectedConnector}
        canTest={Boolean(connectorsData?.can_test)}
        testing={testing !== null && testing === selectedId}
        onTest={(id) => void runTest(id)}
        onClose={() => {
          setSelectedId(null)
          setDrawerTestsOpen(false)
        }}
        canWrite={Boolean(connectorsData?.can_write)}
        keyConfigured={Boolean(connectorsData?.secret_key_configured)}
        fileRefsEnabled={Boolean(connectorsData?.file_refs_enabled)}
        blockedByIdp={selectedConnector ? blockedIdpFor(selectedConnector) : null}
        initialTestsOpen={drawerTestsOpen}
        onSaved={(updated, text) => {
          setConnectorsData((current) =>
            current
              ? {
                  ...current,
                  connectors: current.connectors.map((c) => (c.id === updated.id ? updated : c)),
                }
              : current,
          )
          onNotify('ok', text)
          setLocalReload((n) => n + 1)
          onChanged()
        }}
        onError={(text) => onNotify('error', text)}
      />
    </div>
  )
}
