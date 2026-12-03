import {
  Timeline,
  TimelineConnector,
  TimelineDescription,
  TimelineItem,
  TimelineMarker,
  TimelineTitle,
} from '@ui-sdk/react/timeline'
import { TOOL_NAMES, toolForApp, toolForHop, type Tool } from '../tools'
import type { GrantDetail, Hop } from '../types'
import { RawResponse } from './RawResponse'
import { ToolIcon } from './ToolIcon'
import { appLabel as vendorLabel } from '../labels'

const GLYPHS: Record<string, string> = { ok: '✓', drift: '!', warn: '~', unk: '?' }

/**
 * The full name of the app that owns a step, shown beside its logo. A step
 * with no single owner (e.g. evidence) takes the name of the grant's app.
 */
/** Format a backticked `when` expression into readable condition chips. */
function conditionChips(detail: string): { prefix: string; chips: string[] } | null {
  const match = detail.match(/^(.*?)`([^`]+)`(.*)$/)
  if (!match) return null
  const prefix = match[1].trim()
  const expr = match[2].trim()
  const parts = expr.split(/\s+and\s+/i).map((part) => {
    const eq = part.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*(==|!=)\s*"([^"]*)"$/)
    if (eq) return `${eq[1]} ${eq[2] === '==' ? 'is' : 'is not'} ${eq[3]}`
    const mem = part.match(/^([A-Za-z_][A-Za-z0-9_]*)\s+(not\s+in|in)\s+\[([^\]]*)\]$/)
    if (mem) {
      const vals = mem[3].split(',').map((v) => v.trim().replace(/^"|"$/g, '')).filter(Boolean).join(', ')
      return `${mem[1]} ${mem[2] === 'in' ? 'is one of' : 'is not one of'} ${vals}`
    }
    return part
  })
  return { prefix, chips: parts }
}

function HopDetail({ hop }: { hop: Hop }) {
  if (hop.kind === 'hr_attribute') {
    const parsed = conditionChips(hop.detail)
    if (parsed) {
      return (
        <span className="hop-detail">
          {parsed.prefix ? <span>{parsed.prefix} </span> : null}
          <span className="hop-cond-chips">
            {parsed.chips.map((chip, i) => (
              <span key={i} className="person-account-chip">
                {chip}
              </span>
            ))}
          </span>
        </span>
      )
    }
  }
  return <span className="hop-detail">{hop.detail}</span>
}

function appLabel(hop: Hop, app: string): string {
  const tool = toolForHop(hop.kind, app)
  if (tool !== 'generic') return TOOL_NAMES[tool]
  const fallback = toolForApp(app)
  return fallback === 'generic' ? vendorLabel(app) : TOOL_NAMES[fallback]
}

/** Steps shown with a grant that never decide its result. */
const NON_VERDICT = new Set(['evidence', 'residual'])

/** A plan-gated step is a coverage gap: it never counts as the break. */
function isFailure(hop: Hop): boolean {
  return !NON_VERDICT.has(hop.kind) && !hop.gap && ['drift', 'warn', 'unk'].includes(hop.status)
}

/** The tool sequence a grant crosses, deduped, for the chain strip. */
export function ChainStrip({ detail }: { detail: GrantDetail }) {
  const tools: Tool[] = []
  for (const hop of detail.hops) {
    if (hop.kind === 'hr_attribute') continue
    const tool = toolForHop(hop.kind, detail.app)
    if (tool !== 'generic' && tools[tools.length - 1] !== tool) tools.push(tool)
  }
  const chainLabel = tools.map((t) => TOOL_NAMES[t]).join(' → ') || vendorLabel(detail.app)
  return (
    <div className="path flow-strip" aria-label={chainLabel}>
      {tools.map((tool, index) => (
        <span className="flow-strip-item" key={`${tool}-${index}`}>
          {index > 0 && <span className="flow-strip-arrow" aria-hidden="true">→</span>}
          <ToolIcon tool={tool} size={18} label />
        </span>
      ))}
      <span className="flow-strip-label">{chainLabel}</span>
    </div>
  )
}

/** The hop flow as a timeline: order top to bottom, break marked in place. */
export function FlowTrace({ detail }: { detail: GrantDetail }) {
  const hops = detail.hops
  const isPassing = detail.result === 'conformant'
  const breakIndex = isPassing ? -1 : hops.findIndex(isFailure)

  // Causality: a failing hop may point at the earlier hop it stems from.
  // Both get highlighted, and the spine between them turns solid red.
  const causeOf = new Map<number, number>() // impacted index -> cause index
  // The open finding's root cause wins when the hop does not name one, so
  // the drawer and the root cause list name the same step.
  const findingRoot = isPassing ? undefined : detail.finding?.root_kind
  if (!isPassing) {
    hops.forEach((hop, index) => {
      const cause = hop.caused_by ?? (index === breakIndex && findingRoot && findingRoot !== hop.kind ? findingRoot : null)
      if (!cause) return
      for (let back = index - 1; back >= 0; back -= 1) {
        if (hops[back].kind === cause) {
          causeOf.set(index, back)
          break
        }
      }
    })
  }
  const causedIndexes = new Set(causeOf.values())

  // Connectors to emphasise: every spine segment from the cause to the impact.
  const causeLinks = new Set<number>()
  for (const [impacted, cause] of causeOf) {
    for (let i = cause; i < impacted; i += 1) causeLinks.add(i)
  }

  return (
    <Timeline className="flow" aria-label={`${detail.person.name} · ${detail.chain}`}>
      {hops.map((hop, index) => {
        const status =
          breakIndex === -1
            ? 'complete'
            : index < breakIndex
              ? 'complete'
              : index === breakIndex
                ? 'current'
                : 'upcoming'
        const causeIndex = causeOf.get(index)
        const isCause = causedIndexes.has(index)
        const classes = [
          'flow-item',
          `hop-${hop.status}`,
          NON_VERDICT.has(hop.kind) ? 'hop-evidence' : '',
          hop.gap ? 'hop-gap' : '',
          isCause || (index === breakIndex && causeOf.get(index) === undefined) ? 'hop-rootcause' : '',
          causeIndex !== undefined ? 'hop-impacted' : '',
        ]
          .filter(Boolean)
          .join(' ')
        return (
          <TimelineItem key={hop.ordinal} status={status} className={classes}>
            <TimelineMarker className="flow-marker">
              <ToolIcon tool={toolForHop(hop.kind, detail.app)} size={15} />
              <span className="flow-glyph" aria-hidden="true">
                {GLYPHS[hop.status] ?? '?'}
              </span>
            </TimelineMarker>
            <TimelineConnector
              className={`flow-connector${causeLinks.has(index) ? ' flow-cause' : ''}`}
            />
            <TimelineTitle className="flow-title">
              <span className="flow-app">{appLabel(hop, detail.app)}</span> · {hop.name}
              {/* A failure with no upstream cause is its own root cause (design critique, Next 7). */}
              {(isCause || (index === breakIndex && causeIndex === undefined)) && (
                <span className="cause-tag">Root cause</span>
              )}
              {causeIndex !== undefined && <span className="impact-tag">Impacted</span>}
              {hop.gap && <span className="gap-tag">Coverage gap</span>}
              {hop.kind === 'residual' && <span className="gap-tag">Not part of the result</span>}
            </TimelineTitle>
            <TimelineDescription className="flow-desc">
              <HopDetail hop={hop} />
              {hop.gap && <span className="hop-gap-req">To read this step: {hop.gap}</span>}
              {hop.evidence && <span className="hop-evidence mono">{hop.evidence}</span>}
              {hop.note && <span className="hop-note">{hop.note}</span>}
              {hop.raw && (
                <RawResponse raw={hop.raw} label={`Show the response from ${appLabel(hop, detail.app)}`} />
              )}
            </TimelineDescription>
          </TimelineItem>
        )
      })}
    </Timeline>
  )
}
