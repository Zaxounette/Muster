import { APP_NAME, HOME, ISSUES, NavGlyph, PEOPLE } from '../appMeta'
import type { Glyph, Tab } from '../appMeta'
import { getSettingsTabs } from '../extensions'
import type { CommercialSettingsTab } from '../extensions'
import { initials } from '../format'
import { label } from '../labels'
import { buildCommercialPath, buildPath, inApp } from '../router'
import type { Me, Product, SetupState } from '../types'
import { BrandMark, Wordmark } from './BrandMark'

interface AppSidebarProps {
  product: Product
  tenant: string
  inSettings: boolean
  activeTab: Tab
  activeCommercialTab: string | null
  can: (permission: string) => boolean
  hasFeature: (feature: string) => boolean
  signInOn: boolean
  setupData: SetupState | null
  openFindings: number
  displayName: string
  me: Me
  hasToken: boolean
  onNavigate: (tab: Tab) => void
  onNavigateCommercial: (tab: CommercialSettingsTab) => void
  closeSettings: () => void
  openSettings: () => void
  setAccountOpen: (open: boolean) => void
}

export function AppSidebar({
  product,
  tenant,
  inSettings,
  activeTab,
  activeCommercialTab,
  can,
  hasFeature,
  signInOn: _signInOn,
  setupData,
  openFindings,
  displayName,
  me,
  hasToken,
  onNavigate,
  onNavigateCommercial,
  closeSettings,
  openSettings,
  setAccountOpen,
}: AppSidebarProps) {
  const sectionValue = (members: Tab[], first: Tab): Tab => (members.includes(activeTab) ? activeTab : first)
  const commercialTabs = getSettingsTabs().filter(
    (tab) => (!tab.permission || can(tab.permission)) && (!tab.feature || hasFeature(tab.feature)),
  )

  const navLink = (target: Tab, title: string, isActive: boolean, children: React.ReactNode, ariaLabel?: string) => (
    <a
      className="nav-item"
      href={buildPath(product, target)}
      title={title}
      aria-label={ariaLabel}
      aria-current={isActive ? 'page' : undefined}
      onClick={inApp(() => onNavigate(target))}
    >
      {children}
    </a>
  )

  return (
    <aside className="sidebar">
      <div className="brand">
        <BrandMark product={product} />
        <div className="brand-text">
          <div className="brand-title">{inSettings ? 'Settings' : <Wordmark name={APP_NAME} />}</div>
          <p>{tenant}</p>
        </div>
      </div>

      {inSettings && (
        <button type="button" className="settings-back" title={`Back to ${APP_NAME}`} onClick={closeSettings}>
          <span aria-hidden="true">←</span> <span className="nav-label">Back to {APP_NAME}</span>
        </button>
      )}

      <nav className="nav" aria-label={inSettings ? 'Settings' : 'Pages'}>
        {inSettings ? (
          <>
            {can('connectors:read') &&
              navLink(
                'connectors',
                'Integrations',
                !activeCommercialTab && activeTab === 'connectors',
                <>
                  <NavGlyph name="connectors" />
                  <span className="nav-label">Integrations</span>
                </>,
              )}
            {can('spec:read') &&
              navLink(
                'baselines',
                'Baselines',
                !activeCommercialTab && activeTab === 'baselines',
                <>
                  <NavGlyph name="baselines" />
                  <span className="nav-label">Baselines</span>
                </>,
              )}
            {can('api_tokens:write') &&
              navLink(
                'api-tokens',
                'API tokens',
                !activeCommercialTab && activeTab === 'api-tokens',
                <>
                  <NavGlyph name="api-tokens" />
                  <span className="nav-label">API tokens</span>
                </>,
              )}
            {commercialTabs.map((tab) => (
              <a
                key={tab.id}
                className="nav-item"
                href={buildCommercialPath(tab.path)}
                title={tab.label}
                aria-current={activeCommercialTab === tab.id ? 'page' : undefined}
                onClick={inApp(() => onNavigateCommercial(tab))}
              >
                <NavGlyph
                  name={
                    tab.glyph ??
                    (['slas', 'exceptions', 'owners', 'alerts', 'users'].includes(tab.id)
                      ? (tab.id as Glyph)
                      : 'settings')
                  }
                />
                <span className="nav-label">{tab.label}</span>
              </a>
            ))}
          </>
        ) : (
          <>
            {navLink(
              sectionValue(HOME, 'overview'),
              'Home',
              HOME.includes(activeTab),
              <>
                <NavGlyph name="overview" />
                <span className="nav-label">Home</span>
                {(setupData?.necessary_open ?? 0) > 0 && (
                  <span className="badge neutral">
                    {setupData?.done} of {setupData?.total}
                  </span>
                )}
              </>,
            )}
            {navLink(
              sectionValue(ISSUES, 'findings'),
              'Tests',
              ISSUES.includes(activeTab) || activeTab === 'finding-types',
              <>
                <NavGlyph name="findings" />
                <span className="nav-label">Tests</span>
                {openFindings > 0 && <span className="badge">{openFindings}</span>}
              </>,
            )}
            {navLink(
              sectionValue(PEOPLE, 'people'),
              'People',
              PEOPLE.includes(activeTab),
              <>
                <NavGlyph name="people" />
                <span className="nav-label">People</span>
              </>,
            )}
            {navLink(
              'grants',
              'Access',
              activeTab === 'grants',
              <>
                <NavGlyph name="grants" />
                <span className="nav-label">Access</span>
              </>,
            )}
            {navLink(
              'coverage',
              'Reports',
              activeTab === 'coverage',
              <>
                <NavGlyph name="evidence" />
                <span className="nav-label">Reports</span>
              </>,
            )}
          </>
        )}
      </nav>

      <div className="sidebar-foot">
        {!inSettings && (
          <button type="button" className="nav-item settings-entry" title="Settings" onClick={openSettings}>
            <NavGlyph name="settings" />
            <span className="nav-label">Settings</span>
          </button>
        )}
        <button type="button" className="account-button" onClick={() => setAccountOpen(true)}>
          {/* WCAG 2.5.3 (label in name): the visible text is the name; the hidden text adds the purpose. */}
          <span className="account-avatar small" aria-hidden="true">
            {initials(displayName)}
          </span>
          <span className="account-button-text">
            <span>{displayName}</span>
            <small>
              {label('role', me.role)}
              {hasToken ? ' · token' : ''}
            </small>
          </span>
          <span className="sr-only">, account menu</span>
        </button>
        <div className="sidebar-links">
          <a href="/docs">API docs</a>
          <span aria-hidden="true">·</span>
          <span>{can('findings:write') ? 'Monitored access' : 'Read-only'}</span>
        </div>
      </div>
    </aside>
  )
}
