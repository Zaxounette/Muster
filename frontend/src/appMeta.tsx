import { theIdp } from './idp'
import { formatRelative, parseUtc } from './format'
import type { Overview } from './types'

export type Tab =
  | 'finding-types'
  | 'users'
  | 'api-tokens'
  | 'setup'
  | 'overview'
  | 'people'
  | 'findings'
  | 'grants'
  | 'coverage'
  | 'exits'
  | 'movers'
  | 'leaver-findings'
  | 'connectors'
  | 'baselines'

export const PAGES: Record<Tab, { title: string; subtitle: string }> = {
  'finding-types': {
    title: 'Tests',
    subtitle: 'Enable or disable individual tests.',
  },
  people: {
    title: 'Users',
    get subtitle() {
      return `Users synced from ${theIdp()} and connected apps.`
    },
  },
  setup: {
    title: 'Set up Muster',
    subtitle: 'Complete these steps once to start scheduled baseline verification.',
  },
  overview: {
    title: 'Home',
    subtitle: 'Open issues requiring action and current access health.',
  },
  findings: {
    title: 'Tests',
    subtitle: 'Continuous access and configuration checks run across every user.',
  },
  grants: {
    title: 'Access',
    subtitle: 'Baseline-expected access, verification results, and proof strength.',
  },
  exits: {
    title: 'Users',
    get subtitle() {
      return `Users synced from ${theIdp()} and connected apps.`
    },
  },
  movers: {
    title: 'Users',
    get subtitle() {
      return `Users synced from ${theIdp()} and connected apps.`
    },
  },
  'leaver-findings': {
    title: 'Tests',
    subtitle: 'Continuous access and configuration checks run across every user.',
  },
  coverage: {
    title: 'Reports',
    subtitle: 'How strongly each access is proven across your integrations.',
  },
  connectors: {
    title: 'Integrations',
    subtitle: 'Connected integrations, verification capabilities, and sync health.',
  },
  baselines: {
    title: 'Baselines',
    subtitle: 'Define who gets which access, preview changes, and publish new versions.',
  },
  users: {
    title: 'Users',
    subtitle: 'Local accounts with access to Muster.',
  },
  'api-tokens': {
    title: 'API tokens',
    subtitle: 'API tokens for scripts and tools calling the Muster API.',
  },
}

export type Glyph =
  | 'users'
  | 'api-tokens'
  | 'setup'
  | 'overview'
  | 'people'
  | 'findings'
  | 'grants'
  | 'coverage'
  | 'exits'
  | 'movers'
  | 'settings'
  | 'connectors'
  | 'baselines'
  | 'evidence'
  | 'slas'
  | 'exceptions'
  | 'owners'
  | 'alerts'

/** Small line icons for the sidebar; decorative, the label carries meaning. */
export function NavGlyph({ name }: { name: Glyph }) {
  const paths: Record<Glyph, string> = {
    setup: 'M4 5l2 2 3-3M11 6h6M4 11l2 2 3-3M11 12h6M4 17h3M11 17h6',
    users: 'M7 7.5a2.5 2.5 0 105 0 2.5 2.5 0 00-5 0zM3 17c.8-3 3.3-4.5 6.5-4.5s5.7 1.5 6.5 4.5M14 4.5l1.5 1.5L18 3.5',
    'api-tokens': 'M7 11a4 4 0 113.8-5.2H18v2.5h-2v2h-2V8.5h-3.2A4 4 0 017 11z',
    overview: 'M3 3h6v6H3zM11 3h6v4h-6zM11 9h6v8h-6zM3 11h6v6H3z',
    people: 'M5 7.5a2.5 2.5 0 105 0 2.5 2.5 0 00-5 0zM2 16c.7-2.6 2.8-3.8 5.5-3.8S12.3 13.4 13 16M12.5 5a2.5 2.5 0 110 5M14.5 12.4c1.7.4 2.8 1.6 3.5 3.6',
    findings: 'M10 2l8 14H2L10 2zm0 5v4m0 2.5v.5',
    grants: 'M4 4h12M4 10h12M4 16h8',
    coverage: 'M3 17V11M8 17V7M13 17V9M18 17V3',
    exits: 'M8 3H4v14h4M12 6l4 4-4 4M16 10H8',
    movers: 'M3 7h11l-3-3M17 13H6l3 3',
    settings: 'M10 7a3 3 0 100 6 3 3 0 000-6zM10 2v2.5M10 15.5V18M2 10h2.5M15.5 10H18M4.3 4.3l1.8 1.8M13.9 13.9l1.8 1.8M4.3 15.7l1.8-1.8M13.9 6.1l1.8-1.8',
    slas: 'M10 3a7 7 0 100 14 7 7 0 000-14zM10 6.5V10l2.5 1.5',
    exceptions: 'M10 2.5l6.5 2.5v4.5c0 4-2.8 7-6.5 8-3.7-1-6.5-4-6.5-8V5L10 2.5z',
    owners: 'M10 10a3 3 0 100-6 3 3 0 000 6zM4.5 17c.8-2.8 3-4.2 5.5-4.2s4.7 1.4 5.5 4.2M14.5 4.5a2 2 0 010 4',
    alerts: 'M10 3a4.5 4.5 0 00-4.5 4.5v3.5L4 13.5h12l-1.5-2.5V7.5A4.5 4.5 0 0010 3zM8.5 15.5a1.5 1.5 0 003 0',
    connectors: 'M7 3v4M13 3v4M5 7h10v3a5 5 0 01-10 0V7zM10 15v3',
    evidence: 'M5 2h7l4 4v12H5zM12 2v4h4M8 11l2 2 3-4',
    baselines: 'M4 4h12v12H4zM4 8h12M8 8v8M11 11h3M11 14h2',
  }
  return (
    <svg className="nav-glyph" viewBox="0 0 20 20" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  )
}

export const APP_NAME = 'Muster'

export const SETTINGS_TABS: Tab[] = [
  'connectors',
  'baselines',
  'api-tokens',
]

export const HOME: Tab[] = ['overview', 'setup']
export const ISSUES: Tab[] = ['findings', 'leaver-findings']
export const PEOPLE: Tab[] = ['people', 'movers', 'exits']
export const REPORTS: Tab[] = ['coverage']

export function cadenceLine(cadence: NonNullable<Overview['cadence']>): string {
  const last = cadence.last_full_at ? `Last full sync: ${formatRelative(cadence.last_full_at)}` : 'No full sync yet'
  if (!cadence.scheduler_enabled || !cadence.next_pass_at) return last
  const due = parseUtc(cadence.next_pass_at)
  const next = due && due.getTime() <= Date.now() ? 'Next sync: now' : `Next sync: ${formatRelative(cadence.next_pass_at)}`
  return `${last} · ${next}`
}
