import { useEffect, useState } from 'react'
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from '@ui-sdk/react/drawer'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { formatGraceDuration } from '../format'
import { plural } from '../labels'
import { appName, groupTitle } from '../rootCause'
import { toolForApp } from '../tools'
import type { FindingGroup } from '../types'
import { safeHttpUrl } from '../url'
import { TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'

type FixMode = 'console' | 'yaml'

interface HowToFixDrawerProps {
  open: boolean
  group: FindingGroup
  attentionCount: number
  isLeaverScenario: boolean
  effectiveGraceMinutes: number | null
  canEditSpec: boolean
  canRetest: boolean
  retesting: boolean
  onClose: () => void
  onRetest: () => void
  onAddToBaseline?: () => void
}

function buildBaselineYamlSnippet(group: FindingGroup): string {
  const baselines = group.logic?.baselines ?? []
  if (baselines.length > 0) {
    const first = baselines[0]
    const grantLines = first.grants.map((g) => {
      const parts = [`      - app: ${g.app}`]
      if (g.group) parts.push(`        group: ${g.group}`)
      if (g.role) parts.push(`        role: ${g.role}`)
      if (g.binding) parts.push(`        binding: ${g.binding}`)
      if (g.scope) parts.push(`        scope: ${g.scope}`)
      return parts.join('\n')
    })
    return `baselines:\n  - id: ${first.id}\n    when: ${first.when}\n    grant:\n${grantLines.join('\n')}`
  }
  const targetBaseline =
    group.baseline_id && group.baseline_id !== 'no-baseline' ? group.baseline_id : 'my-baseline'
  const targetGroup =
    group.group || group.members[0]?.group || group.members[0]?.resource || 'group-name'
  return `baselines:\n  - id: ${targetBaseline}\n    when: department == "Engineering"\n    grant:\n      - app: ${group.app}\n        group: ${targetGroup}`
}

export function HowToFixDrawer({
  open,
  group,
  attentionCount,
  isLeaverScenario,
  effectiveGraceMinutes,
  canEditSpec,
  canRetest,
  retesting,
  onClose,
  onRetest,
  onAddToBaseline,
}: HowToFixDrawerProps) {
  const [mode, setMode] = useState<FixMode>('console')
  const [copied, setCopied] = useState(false)
  const [prevKey, setPrevKey] = useState(`${open}:${group.id}`)

  const currentKey = `${open}:${group.id}`
  if (currentKey !== prevKey) {
    setPrevKey(currentKey)
    if (open) {
      setMode('console')
      setCopied(false)
    }
  }

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open, onClose])

  const supportsBaselineYaml = group.issue === 'break' && !isLeaverScenario
  const effectiveMode: FixMode = supportsBaselineYaml ? mode : 'console'

  const steps =
    group.fix && group.fix.length > 0
      ? group.fix
      : group.remedy?.steps && group.remedy.steps.length > 0
        ? group.remedy.steps
        : []

  const consoleUrl = safeHttpUrl(group.remedy?.console_url)
  const consoleLabel = group.remedy?.console_label || `Open ${appName(group.app)} Admin`

  const uniqueResources: string[] = []
  const seen = new Set<string>()
  for (const m of group.members) {
    const res = m.resource || m.group
    if (res && !seen.has(res)) {
      seen.add(res)
      uniqueResources.push(res)
    }
  }
  if (uniqueResources.length === 0 && group.group) {
    uniqueResources.push(group.group)
  }
  const shownResources = uniqueResources.slice(0, 6)
  const extraResources = uniqueResources.length - shownResources.length

  const yamlSnippet = supportsBaselineYaml ? buildBaselineYamlSnippet(group) : ''
  const slaPolicy = group.logic?.sla_policy
  const showGraceFooter = group.issue === 'break' && slaPolicy && !slaPolicy.zero_sla

  const subtitle =
    attentionCount > 0
      ? `${groupTitle(group)} · ${plural(attentionCount, 'item')} ${attentionCount === 1 ? 'needs' : 'need'} attention`
      : groupTitle(group)

  const copyYaml = () => {
    void navigator.clipboard?.writeText(yamlSnippet).then(() => {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    })
  }

  return (
    <Drawer
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      side="right"
    >
      <DrawerBackdrop className="drawer-backdrop" onClick={onClose} />
      <DrawerContent className="drawer fix-drawer" aria-label="How to fix">
        <div className="drawer-head">
          <div className="fix-head-main">
            <span className="connector-logo">
              <ToolIcon tool={toolForApp(group.app)} size={22} />
            </span>
            <div>
              <DrawerTitle className="drawer-title">How to fix</DrawerTitle>
              <DrawerDescription className="list-sub">{subtitle}</DrawerDescription>
            </div>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close" onClick={onClose}>
            ×
          </DrawerClose>
        </div>

        <div className="fix-meta-strip">
          <TestStatusPill
            phase={group.phase}
            status={group.status}
            overdueMinutes={group.overdue_minutes}
          />
          {shownResources.map((res) => (
            <span key={res} className="tag mono">
              {res}
            </span>
          ))}
          {extraResources > 0 && <span className="tag">+{extraResources} more</span>}
        </div>

        {supportsBaselineYaml && (
          <div className="fix-mode-bar">
            <SegmentedControl
              aria-label="Remediation mode"
              className="seg fix-seg"
              value={effectiveMode}
              onValueChange={(next) => {
                if (next === 'console' || next === 'yaml') setMode(next)
              }}
            >
              <SegmentedControlIndicator className="seg-indicator" />
              <SegmentedControlItem value="console" className="seg-item">
                Admin Console
              </SegmentedControlItem>
              <SegmentedControlItem value="yaml" className="seg-item">
                Baseline YAML
              </SegmentedControlItem>
            </SegmentedControl>
          </div>
        )}

        <div className="drawer-body fix-stepper">
          {effectiveMode === 'console' ? (
            steps.length > 0 ? (
              steps.map((step, idx) => (
                <div key={`${idx}-${step}`} className="fix-step">
                  <span className="fix-step-badge" aria-hidden="true">
                    {idx + 1}
                  </span>
                  <span className="fix-step-line" aria-hidden="true" />
                  <p className="fix-step-desc">{step}</p>
                  {idx === 0 && consoleUrl && (
                    <div className="fix-step-action">
                      <a
                        className="btn small"
                        href={consoleUrl}
                        target="_blank"
                        rel="noreferrer noopener"
                      >
                        <ToolIcon tool={toolForApp(group.app)} size={13} />
                        <span>{consoleLabel} ↗</span>
                      </a>
                    </div>
                  )}
                </div>
              ))
            ) : (
              <div className="fix-step">
                <span className="fix-step-badge" aria-hidden="true">
                  1
                </span>
                <div className="fix-step-title">Review affected access in {appName(group.app)}</div>
                <p className="fix-step-desc">
                  Inspect the listed items in {appName(group.app)}, align them with your expected access policy, then
                  select Retest now below.
                </p>
                {consoleUrl && (
                  <div className="fix-step-action">
                    <a
                      className="btn small"
                      href={consoleUrl}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      <ToolIcon tool={toolForApp(group.app)} size={13} />
                      <span>{consoleLabel} ↗</span>
                    </a>
                  </div>
                )}
              </div>
            )
          ) : (
            <>
              <div className="fix-step">
                <span className="fix-step-badge" aria-hidden="true">
                  1
                </span>
                <span className="fix-step-line" aria-hidden="true" />
                <div className="fix-step-title">Declare intentional access in Muster spec</div>
                <p className="fix-step-desc">
                  If these users are expected to hold this access, add the grant target to the matching baseline in your
                  Muster YAML specification.
                </p>
                <div className="fix-code-card">
                  <div className="fix-code-head">
                    <span>baselines YAML</span>
                    <button type="button" className="fix-copy-btn" onClick={copyYaml}>
                      {copied ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  <pre className="fix-code-pre">{yamlSnippet}</pre>
                </div>
              </div>

              {canEditSpec && group.members.length > 0 && onAddToBaseline && (
                <div className="fix-step">
                  <span className="fix-step-badge" aria-hidden="true">
                    2
                  </span>
                  <span className="fix-step-line" aria-hidden="true" />
                  <div className="fix-step-title">Or add directly via Baseline Editor</div>
                  <p className="fix-step-desc">
                    Editors with <code>spec:write</code> can append this grant target without leaving the dashboard.
                  </p>
                  <div className="fix-step-action">
                    <button type="button" className="btn small" onClick={onAddToBaseline}>
                      + Add to baseline…
                    </button>
                  </div>
                </div>
              )}

              <div className="fix-step">
                <span className="fix-step-badge" aria-hidden="true">
                  {canEditSpec && group.members.length > 0 && onAddToBaseline ? 3 : 2}
                </span>
                <div className="fix-step-title">Publish and verify convergence</div>
                <p className="fix-step-desc">
                  Select Retest now below or wait for the next sync to confirm evaluated items return to Passing.
                </p>
              </div>
            </>
          )}
        </div>

        <div className="fix-drawer-foot">
          <span className="list-sub">
            {showGraceFooter
              ? `Grace period: ${formatGraceDuration(effectiveGraceMinutes)}`
              : 'Immediate check'}
          </span>
          <div className="fix-drawer-foot-actions">
            <button type="button" className="btn" onClick={onClose}>
              Close
            </button>
            <button
              type="button"
              className="btn primary"
              disabled={!canRetest || retesting}
              title={!canRetest ? 'Requires reconcile:run permission' : undefined}
              onClick={onRetest}
            >
              {retesting ? 'Retesting…' : '↻ Retest now'}
            </button>
          </div>
        </div>
      </DrawerContent>
    </Drawer>
  )
}
