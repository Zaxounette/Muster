import { useState } from 'react'
import type { ReactNode } from 'react'
import { api, errorMessage } from '../api'
import { appLabel } from '../labels'
import { toolForApp } from '../tools'
import type { SetupPlugin, SetupState, SetupStep } from '../types'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

// The first-run setup checklist (design critique, Later 13, board 9). The
// choices come from the plugin registry: the core knows no vendors.

export type SetupTarget = 'connectors' | 'baselines'

interface SetupChecklistProps {
  data: SetupState
  /** settings:write — can change connectors and confirm the baselines. */
  canAdmin: boolean
  onOpen: (target: SetupTarget) => void
  onChanged: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

const TITLE: Record<SetupStep['key'], string> = {
  hris: 'Connect your HRIS',
  directory: 'Connect at least one identity provider',
  apps: 'Connect each application',
  baselines: 'Review the baselines',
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

export function SetupChecklist({ data, canAdmin, onOpen, onChanged, onNotify }: SetupChecklistProps) {
  const [busy, setBusy] = useState(false)
  const reqSteps = data.steps.filter((s) => s.necessary)
  const reqDone = reqSteps.filter((s) => s.done).length
  const optSteps = data.steps.filter((s) => !s.necessary)
  const optDone = optSteps.filter((s) => s.done).length
  const pct = Math.round((100 * reqDone) / (reqSteps.length || 1))
  const step = (key: SetupStep['key']) => data.steps.find((s) => s.key === key) as SetupStep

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

  const action = (text: string, target: SetupTarget, primary = false) =>
    canAdmin ? (
      <button type="button" className={`btn ${primary ? 'primary' : ''}`} onClick={() => onOpen(target)}>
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

  const viewLink = (target: SetupTarget) => (
    <button type="button" className="btn ghost" onClick={() => onOpen(target)}>
      View
    </button>
  )

  const body: Record<SetupStep['key'], { text: ReactNode; extra?: ReactNode; act: ReactNode }> = {
    hris: {
      text: hris?.done
        ? 'Muster reads user attributes, group membership, and start, move and end dates from your HR system.'
        : 'Workday, SAP SuccessFactors, Rippling, BambooHR and others. Muster reads user attributes (such as department, title and manager), group membership, and start, move and end dates from your HR system. Without it, Muster uses the data in your identity provider.',
      act: hris?.done ? null : action('Connect an HRIS', 'connectors'),
    },
    directory: {
      text: dir.done
        ? `Muster reads users, groups, rules and pushes from ${dir.enabled?.join(', ')}. Read-only.`
        : 'Microsoft Entra ID, Okta, JumpCloud, Keycloak and others. Muster reads users, groups, rules and pushes from each identity provider that you connect.',
      extra: !dir.done && (dir.choices ?? []).map((p) => <Needs key={p.id} plugin={p} />),
      act: dir.done ? viewLink('connectors') : action(
        dir.choices?.length === 1 ? `Connect ${dir.choices[0].label}` : 'Open Integrations', 'connectors', true),
    },
    apps: {
      text: apps.done
        ? `Each app that the baselines use has an active integration: ${(apps.apps_used ?? []).map(appLabel).join(', ')}.`
        : (apps.apps_missing ?? []).length
          ? `Each app proves that access arrived. Connect the apps that the baselines use: ${(apps.apps_missing ?? []).map(appLabel).join(', ')}.`
          : 'Each app proves that access arrived. Connect the apps that the baselines use.',
      extra: !apps.done && (apps.choices ?? []).length > 0 && (
        <div className="setup-apps">
          {/* Each card says what the app proves; what it needs is in its connection drawer. */}
          {(apps.choices ?? []).map((p) => (
            <div key={p.id} className={`setup-app${p.enabled ? ' on' : ''}`}>
              <div className="setup-app-title">
                <ToolIcon tool={toolForApp(p.apps[0] ?? p.id)} size={18} />
                <strong>{p.label}</strong>
                {p.enabled && <StatusPill tone="ok" label="Connected" />}
              </div>
              <p>{p.description}</p>
            </div>
          ))}
        </div>
      ),
      act: apps.done ? viewLink('connectors') : apps.blocked ? (
        <button type="button" className="btn" disabled aria-describedby="setup-after-1">
          After step 1
        </button>
      ) : action('Open Integrations', 'connectors'),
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
      <section className="card setup-progress" aria-label="Setup progress">
        <strong>
          {reqDone} of {reqSteps.length} required steps done · {optDone} of {optSteps.length} optional
        </strong>
        <span className="setup-bar" role="img" aria-label={`${reqDone} of ${reqSteps.length} required steps done`}>
          <span style={{ width: `${Math.max(pct, 2)}%` }} />
        </span>
        <span className="muted">Steps 1 to 3 are required</span>
      </section>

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
    </div>
  )
}
