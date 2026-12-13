import { useEffect, useState } from 'react'
import { api } from '../api'
import { idpTitle } from '../idp'
import { plural } from '../labels'
import { toolForApp } from '../tools'
import type { BaselineGrant, DiscoveredBaseline } from '../types'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'
import type { CondRow } from './baselineYaml'

export interface StarterPattern {
  title: string
  desc: string
  id: string
  conditions: CondRow[]
  grants: BaselineGrant[]
}

const STARTER_PATTERNS: StarterPattern[] = [
  {
    title: 'Department → Workspace & Slack',
    desc: 'Give a department its core Google group and Slack user group.',
    id: 'sales-emea',
    conditions: [{ attribute: 'department', op: 'is', value: 'Sales' }],
    grants: [
      { app: 'workspace', group: 'sales-team', role: 'member' },
      { app: 'slack', group: 'sales-emea', role: 'member' },
    ],
  },
  {
    title: 'Engineering → Google Cloud (GCP) IAM',
    desc: 'Verify a Google group and its IAM role binding on a project.',
    id: 'eng-cloud',
    conditions: [{ attribute: 'department', op: 'is', value: 'Engineering' }],
    grants: [
      {
        app: 'gcp',
        path: 'group',
        group: 'eng-platform',
        binding: 'roles/container.developer',
        scope: 'projects/platform-prod',
      },
    ],
  },
  {
    title: 'Contractor baseline',
    desc: 'Scope contractor access from directory workerType.',
    id: 'contractors',
    conditions: [{ attribute: 'workerType', op: 'is', value: 'Contractor' }],
    grants: [{ app: 'slack', group: 'contractors', role: 'member' }],
  },
]

interface BaselineStarterProps {
  onBack: () => void
  onPickDiscovered: (candidate: DiscoveredBaseline) => void
  onPickPattern: (pattern: StarterPattern) => void
  onStartFromScratch: () => void
  onStartFromPaste: () => void
}

/**
 * Stage 1 — Guided New baseline Starter (/settings/baselines/new).
 * Centered 860px layout with Discovered from <IdP> (zero count pill) and Starter Patterns.
 */
export function BaselineStarter({
  onBack,
  onPickDiscovered,
  onPickPattern,
  onStartFromScratch,
  onStartFromPaste,
}: BaselineStarterProps) {
  const [candidates, setCandidates] = useState<DiscoveredBaseline[]>([])

  useEffect(() => {
    let cancelled = false
    api
      .discoverBaselines()
      .then((res) => {
        if (!cancelled) {
          setCandidates(res.candidates ?? [])
        }
      })
      .catch(() => {
        if (!cancelled) setCandidates([])
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="bl-sentence-wrap">
      <nav className="bl-crumb-bar" aria-label="Breadcrumb">
        <div className="bl-crumb">
          <button type="button" className="bl-crumb-link" onClick={onBack}>
            ← Baselines
          </button>
          <span aria-hidden="true">/</span>
          <span className="bl-crumb-current">New baseline</span>
        </div>
      </nav>

      <header className="bl-starter-head">
        <h1 className="bl-page-title">New baseline</h1>
        <div className="bl-starter-actions">
          <button type="button" className="btn" onClick={onStartFromPaste}>
            Paste YAML block…
          </button>
          <button type="button" className="btn primary" onClick={onStartFromScratch}>
            + Start from scratch
          </button>
        </div>
      </header>

      {candidates.length > 0 && (
        <section className="bl-starter-section" aria-label={`Discovered from ${idpTitle()}`}>
          <div className="bl-starter-section-head">
            <ToolIcon tool={toolForApp('idp')} size={16} />
            <h2 className="bl-starter-section-title">Discovered from {idpTitle()}</h2>
          </div>
          <div className="bl-starter-grid">
            {candidates.map((candidate) => (
              <button
                key={candidate.id}
                type="button"
                className="bl-starter-card"
                onClick={() => onPickDiscovered(candidate)}
              >
                <div className="bl-starter-card-body">
                  <div className="bl-starter-card-top">
                    <span className="bl-starter-card-id mono">{candidate.id}</span>
                    <StatusPill tone="ok" label={`${Math.round(candidate.confidence * 100)}% match`} dot={false} />
                  </div>
                  <div className="bl-starter-card-desc">
                    {plural(candidate.cohort_size, 'user')} share {plural(candidate.grants.length, 'group')}
                  </div>
                  <div className="bl-starter-pills">
                    {candidate.grants.map((g, idx) => (
                      <span key={`${g.app}-${g.group}-${idx}`} className="bl-chip">
                        <ToolIcon tool={toolForApp(g.app)} size={12} />
                        {g.group}
                      </span>
                    ))}
                  </div>
                </div>
                <span className="bl-starter-cta">Review &amp; edit →</span>
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="bl-starter-section" aria-label="Or start from a pattern">
        <div className="bl-starter-section-head">
          <h2 className="bl-starter-section-title">Or start from a pattern</h2>
        </div>
        <div className="bl-starter-grid">
          {STARTER_PATTERNS.map((pattern) => (
            <button
              key={pattern.id}
              type="button"
              className="bl-starter-card"
              onClick={() => onPickPattern(pattern)}
            >
              <div className="bl-starter-card-body">
                <div className="bl-starter-card-title">{pattern.title}</div>
                <div className="bl-starter-card-desc">{pattern.desc}</div>
              </div>
              <span className="bl-starter-cta">Use pattern →</span>
            </button>
          ))}
          <button type="button" className="bl-starter-card" onClick={onStartFromPaste}>
            <div className="bl-starter-card-body">
              <div className="bl-starter-card-title">Paste YAML block</div>
              <div className="bl-starter-card-desc">Paste a baseline from Git, Slack, or another tenant.</div>
            </div>
            <span className="bl-starter-cta">Open YAML editor →</span>
          </button>
        </div>
      </section>
    </div>
  )
}
