import { TabsList, TabsTab } from '@ui-sdk/react/tabs'
import { APP_NAME, HOME, ISSUES, NavGlyph, PEOPLE } from '../appMeta'
import type { Tab } from '../appMeta'
import { initials } from '../format'
import { label } from '../labels'
import type { Me, Product, SetupState } from '../types'
import { BrandMark, Wordmark } from './BrandMark'

interface AppSidebarProps {
  product: Product
  tenant: string
  inSettings: boolean
  activeTab: Tab
  can: (permission: string) => boolean
  signInOn: boolean
  setupData: SetupState | null
  openFindings: number
  displayName: string
  me: Me
  hasToken: boolean
  closeSettings: () => void
  openSettings: () => void
  setTypeFocus: (id: string | null) => void
  setAccountOpen: (open: boolean) => void
}

export function AppSidebar({
  product,
  tenant,
  inSettings,
  activeTab,
  can,
  signInOn: _signInOn,
  setupData,
  openFindings,
  displayName,
  me,
  hasToken,
  closeSettings,
  openSettings,
  setTypeFocus: _setTypeFocus,
  setAccountOpen,
}: AppSidebarProps) {
  const sectionValue = (members: Tab[], first: Tab): Tab => (members.includes(activeTab) ? activeTab : first)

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

      <TabsList className="nav" aria-label={inSettings ? 'Settings' : 'Pages'}>
        {inSettings ? (
          <>
            {can('connectors:read') && (
              <TabsTab className="nav-item" value="connectors" title="Integrations">
                <NavGlyph name="connectors" />
                <span className="nav-label">Integrations</span>
              </TabsTab>
            )}
            {can('spec:read') && (
              <TabsTab className="nav-item" value="baselines" title="Baselines">
                <NavGlyph name="baselines" />
                <span className="nav-label">Baselines</span>
              </TabsTab>
            )}
            {can('api_tokens:write') && (
              <TabsTab className="nav-item" value="api-tokens" title="API tokens">
                <NavGlyph name="api-tokens" />
                <span className="nav-label">API tokens</span>
              </TabsTab>
            )}
          </>
        ) : (
          <>
            <TabsTab className="nav-item" value={sectionValue(HOME, 'overview')} title="Home">
              <NavGlyph name="overview" />
              <span className="nav-label">Home</span>
              {(setupData?.necessary_open ?? 0) > 0 && (
                <span className="badge neutral">
                  {setupData?.done} of {setupData?.total}
                </span>
              )}
            </TabsTab>
            <TabsTab className="nav-item" value={sectionValue(ISSUES, 'findings')} title="Tests">
              <NavGlyph name="findings" />
              <span className="nav-label">Tests</span>
              {openFindings > 0 && <span className="badge">{openFindings}</span>}
            </TabsTab>
            <TabsTab className="nav-item" value={sectionValue(PEOPLE, 'people')} title="People">
              <NavGlyph name="people" />
              <span className="nav-label">People</span>
            </TabsTab>
            <TabsTab className="nav-item" value="grants" title="Access">
              <NavGlyph name="grants" />
              <span className="nav-label">Access</span>
            </TabsTab>
            <TabsTab className="nav-item" value="coverage" title="Reports">
              <NavGlyph name="evidence" />
              <span className="nav-label">Reports</span>
            </TabsTab>
          </>
        )}
      </TabsList>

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
