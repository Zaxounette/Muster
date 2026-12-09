import { setIdpName } from './idp'
import { subjectFromQuery, subjectParam } from './subject'
import { useCallback, useEffect, useState, useRef } from 'react'
import { NAVIGATE_EVENT, VIEW_KEYS, buildCommercialPath, buildPath, normalizeLegacyUrl, parseRoute, viewQuery } from './router'
import type { RoutePage } from './router'
import { getSettingsTabs } from './extensions'
import type { CommercialSettingsTab } from './extensions'
import { createToaster } from '@ui-sdk/react/toast'
import {
  ApiError,
  UNAUTHORIZED_EVENT,
  api,
  errorMessage,
  getToken,
  setToken,
} from './api'
import {
  APP_NAME,
  ISSUES,
  PAGES,
  SETTINGS_TABS,
  cadenceLine,
} from './appMeta'
import type { Tab } from './appMeta'
import { AccountDrawer } from './components/AccountDrawer'
import { AppPanels } from './components/AppPanels'
import { AppSidebar } from './components/AppSidebar'
import { GrantDrawer } from './components/GrantDrawer'
import { LoginScreen } from './components/LoginScreen'
import { BrandMark, Wordmark } from './components/BrandMark'
import type { SetupTarget } from './components/SetupChecklist'
import { CapabilitiesContext } from './capabilitiesContext'
import { SetupContext } from './setupContext'
import { AppToast } from './components/Toast'
import { formatRelative, formatTenantName } from './format'
import { useOverview, useSetup, useTestsSummary } from './hooks'
import { label } from './labels'
import { useTheme } from './theme'
import type { Capabilities, Me, PersonEntry, PersonFilter, Product } from './types'

export default function App() {
  // Normalize legacy /ui/*, /, /home URLs to root paths once on mount.
  useEffect(() => {
    normalizeLegacyUrl()
  }, [])
  // The URL is the source of the page: /tests, /people, /access, /reports, /settings/*.
  const [tab, setTab] = useState<Tab>(() => {
    const route = parseRoute(window.location.pathname)
    if (route.page) return route.page as Tab
    return 'findings'
  })
  const [commercialTabId, setCommercialTabId] = useState<string | null>(
    () => parseRoute(window.location.pathname).commercialTab ?? null,
  )
  const product: Product = 'baseline'
  // An open test detail (/tests/rc/<id>), baseline editor (/settings/baselines/<new|id>), and person drawer (/people/<id>).
  const [rcFocus, setRcFocus] = useState<string | null>(() => parseRoute(window.location.pathname).rc)
  const [typeFocus, setTypeFocus] = useState<string | null>(() => parseRoute(window.location.pathname).typeId ?? null)
  const [baselineEditId, setBaselineEditId] = useState<string | null>(
    () => parseRoute(window.location.pathname).baselineEditId ?? null,
  )
  // A finding type's page belongs to Settings > Finding types: leaving it ignores the type.
  const activeTypeFocus = tab === 'finding-types' ? typeFocus : null
  const activeBaselineEditId = tab === 'baselines' ? baselineEditId : null
  const [paneId, setPaneId] = useState<string | null>(() => parseRoute(window.location.pathname).personId)
  // The product page to return to when the viewer leaves the settings menu.
  const [returnTab, setReturnTab] = useState<Tab | null>(null)
  // From the people directory: the findings page shows only this person.
  const [personFilter, setPersonFilter] = useState<PersonFilter | null>(() => {
    const id = new URLSearchParams(window.location.search).get('person')
    return id ? { id, name: '', email: '', notInIdp: id.startsWith('acct:') } : null
  })
  // The person pane, opened from the people directory.
  const [paneFor, setPaneFor] = useState<PersonEntry | null>(null)
  const closePane = useCallback(() => {
    setPaneFor(null)
    setPaneId(null)
  }, [])
  const [version, setVersion] = useState(0)
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const hasFeature = useCallback(
    (feature: string) => Boolean(capabilities?.features[feature]),
    [capabilities],
  )
  const [me, setMe] = useState<Me | null>(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [needsAuth, setNeedsAuth] = useState(false)
  const [authError, setAuthError] = useState<string | null>(null)
  const [accountOpen, setAccountOpen] = useState(false)
  // M1: the drawer's key is a grant id or "risk:<id>" (see subject.ts).
  const [grantId, setGrantId] = useState<string | null>(() => subjectFromQuery(new URLSearchParams(window.location.search)))
  const [reconciling, setReconciling] = useState(false)
  const [connectorsAttentionCount, setConnectorsAttentionCount] = useState(0)
  const [toaster] = useState(() => createToaster())
  const [theme, setTheme] = useTheme()

  const authReady = !authLoading && !needsAuth

  const overview = useOverview(version, 'baseline', authReady)
  const testsSummary = useTestsSummary(version, authReady)
  // First-run setup (design critique, Later 13).
  const setup = useSetup(version, authReady)
  useEffect(() => {
    setIdpName(setup.data?.idp_name)
  }, [setup.data?.idp_name])

  // The tab title follows the product and the page: "Findings · Baseline Watch".
  useEffect(() => {
    const pageTitle = PAGES[tab]?.title
    document.title = pageTitle ? `${pageTitle} · ${APP_NAME}` : APP_NAME
  }, [tab, product])

  const loadMe = useCallback(async () => {
    try {
      const current = await api.me()
      setMe(current)
      setNeedsAuth(current.auth_mode === 'team' && !current.authenticated)
      setAuthError(null)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setMe(null)
        setNeedsAuth(true)
      } else {
        setAuthError(errorMessage(error))
      }
    } finally {
      setAuthLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!authReady) return
    const controller = new AbortController()
    api
      .capabilities(controller.signal)
      .then((body) => {
        if (!controller.signal.aborted) setCapabilities(body)
      })
      .catch(() => undefined)
    return () => {
      controller.abort()
    }
  }, [authReady])

  useEffect(() => {
    // Data fetching is the external system here; the async state updates are
    // intentional and land after the request resolves.
    // eslint-disable-next-line react/set-state-in-effect
    void loadMe()
  }, [loadMe])

  useEffect(() => {
    const handleUnauthorized = (event: Event) => {
      const detail = (event as CustomEvent<{ hadToken?: boolean }>).detail
      setNeedsAuth(true)
      setMe(null)
      setAccountOpen(false)
      setAuthError(
        detail?.hadToken
          ? 'The server did not accept that token. Make sure that MUSTER_API_TOKENS contains it.'
          : null,
      )
    }
    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized)
    return () =>
      window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized)
  }, [])

  useEffect(() => () => toaster.dismiss(), [toaster])

  const refresh = useCallback(() => setVersion((value) => value + 1), [])

  const userId = me?.user.id ?? null
  const signedIn = userId !== null

  const openFindingType = (id: string) => {
    setTab('finding-types')
    setTypeFocus(id)
  }

  const openRootCause = (target: Product, id: string) => {
    setTab(target === 'leavers' ? 'leaver-findings' : 'findings')
    setRcFocus(id)
  }

  const openGracePeriods = useCallback((focusKey?: string | null, fromGroupId?: string | null) => {
    const params = new URLSearchParams()
    if (focusKey) params.set('focus', focusKey)
    if (fromGroupId) params.set('from', fromGroupId)
    pendingSearch.current = params.toString()
    setReturnTab(tab)
    setCommercialTabId(null)
    setRcFocus(null)
    setTab('grace-periods')
  }, [tab])

  const notify = useCallback(
    (kind: 'ok' | 'error', text: string) => {
      if (kind === 'ok') toaster.success(text)
      else toaster.error(text)
    },
    [toaster],
  )

  const openGrant = useCallback((id: string) => setGrantId(id), [])

  // A link can open a page with its own filters (M2: "Open the risks").
  const pendingSearch = useRef<string | null>(null)

  // State -> URL. A new page or a drawer is a history entry (Back works);
  // the page's own filters stay in the query string when the page stays.
  const urlPage: RoutePage = tab as RoutePage
  const urlPerson = paneFor?.person_id ?? paneId
  const matchedCommercialTab = commercialTabId
    ? (getSettingsTabs().find((t) => t.id === commercialTabId) ?? null)
    : null
  useEffect(() => {
    const [path] = matchedCommercialTab
      ? [buildCommercialPath(matchedCommercialTab.path)]
      : buildPath(product, urlPage, rcFocus, urlPerson, activeTypeFocus, activeBaselineEditId).split('?')
    const samePage = window.location.pathname === path
    const params = new URLSearchParams(samePage ? window.location.search : (pendingSearch.current ?? ''))
    pendingSearch.current = null
    // M8: the view's own query. Issues and Access keep "movers" (their own filter).
    const own = viewQuery(urlPage)
    for (const key of VIEW_KEYS) {
      if (own[key]) params.set(key, own[key])
      else if (
        !(
          (key === 'lifecycle' &&
            ((urlPage === 'findings' && params.get(key) === 'movers') ||
              (urlPage === 'grants' && ['movers', 'leavers'].includes(params.get(key) ?? '')) ||
              urlPage === 'people')) ||
          (key === 'show' && urlPage === 'people' && ['moved', 'left'].includes(params.get(key) ?? ''))
        )
      )
        params.delete(key)
    }
    const before = new URLSearchParams(window.location.search)
    params.delete('grant')
    params.delete('risk')
    if (grantId) params.set(...subjectParam(grantId))
    if (personFilter?.id) params.set('person', personFilter.id)
    else params.delete('person')
    const search = params.toString()
    const url = path + (search ? `?${search}` : '')
    if (url === window.location.pathname + window.location.search) return
    const grantBefore = subjectFromQuery(before) ?? ''
    // Closing a drawer that has its own history entry goes back one step, so
    // Back after a close does not open the drawer again.
    const drawerEntry = (window.history.state as { bwDrawer?: boolean } | null)?.bwDrawer
    if (samePage && grantBefore && !grantId && drawerEntry) {
      window.history.back()
      return
    }
    const newEntry = !samePage || grantBefore !== (grantId ?? '')
    if (newEntry) window.history.pushState(grantId ? { bwDrawer: true } : null, '', url)
    else window.history.replaceState(window.history.state, '', url)
    if (!samePage) window.dispatchEvent(new Event(NAVIGATE_EVENT))
  }, [product, urlPage, rcFocus, urlPerson, grantId, personFilter, activeTypeFocus, activeBaselineEditId, matchedCommercialTab])

  // URL -> state: Back, Forward, and in-app URL parameter updates.
  useEffect(() => {
    const syncFromUrl = () => {
      const route = parseRoute(window.location.pathname, window.location.search)
      const query = new URLSearchParams(window.location.search)
      setTab((route.page as Tab | null) ?? 'findings')
      setCommercialTabId(route.commercialTab ?? null)
      setRcFocus(route.rc)
      setTypeFocus(route.typeId ?? null)
      setBaselineEditId(route.baselineEditId ?? null)
      setPaneId(route.personId)
      if (!route.personId) setPaneFor(null)
      setGrantId(subjectFromQuery(query))
      const person = query.get('person')
      setPersonFilter((current) =>
        person ? (current?.id === person ? current : { id: person, name: '', email: '', notInIdp: person.startsWith('acct:') }) : null,
      )
    }
    window.addEventListener('popstate', syncFromUrl)
    window.addEventListener(NAVIGATE_EVENT, syncFromUrl)
    return () => {
      window.removeEventListener('popstate', syncFromUrl)
      window.removeEventListener(NAVIGATE_EVENT, syncFromUrl)
    }
  }, [])

  // A person from the URL: look up the name (the URL holds the id only).
  useEffect(() => {
    if (!authReady) return
    const needName = personFilter && !personFilter.name
    const needPane = paneId && (!paneFor || (paneFor.person_id ?? '') !== paneId)
    if (!needName && !needPane) return
    const controller = new AbortController()
    api
      .people(controller.signal)
      .then((body) => {
        if (controller.signal.aborted) return
        if (needName) {
          const entry = body.people.find((p) => p.person_id === personFilter?.id)
          setPersonFilter((current) =>
            current && entry
              ? { ...current, name: entry.name, email: entry.email, notInIdp: entry.flags.includes('not_in_idp') }
              : current && !current.name
                ? { ...current, name: current.id ?? '' }
                : current,
          )
        }
        if (needPane) {
          const entry = body.people.find((p) => p.person_id === paneId)
          if (entry) setPaneFor(entry)
        }
      })
      .catch(() => undefined)
    return () => {
      controller.abort()
    }
  }, [authReady, personFilter, paneId, paneFor])
  const closeGrant = useCallback(() => setGrantId(null), [])

  const authenticated = useCallback(() => {
    setNeedsAuth(false)
    setAuthError(null)
    setAccountOpen(false)
    void loadMe()
    refresh()
  }, [loadMe, refresh])

  const handleToken = (token: string) => {
    setToken(token)
    authenticated()
  }

  const signOut = async () => {
    if (me?.kind === 'session') {
      try {
        await api.logout()
      } catch {
        // The cookie may already be gone; local state still clears.
      }
    }
    setToken(null)
    setMe(null)
    setNeedsAuth(true)
    setAuthError(null)
    setAccountOpen(false)
    setGrantId(null)
  }

  const can = useCallback(
    (permission: string) =>
      me !== null &&
      (me.permissions.includes('*') || me.permissions.includes(permission)),
    [me],
  )

  useEffect(() => {
    if (!authReady || !can('connectors:read')) return
    let cancelled = false
    api
      .connectors()
      .then((body) => {
        if (cancelled) return
        const attn =
          (body.summary.degraded ?? 0) +
          (body.summary.error ?? 0) +
          (body.summary.misconfigured ?? 0)
        setConnectorsAttentionCount(attn)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [authReady, can, version])

  const runReconcile = async () => {
    setReconciling(true)
    try {
      const result = await api.reconcile('full')
      // No counts here: a run covers every lifecycle, and the pages show each
      // count with its own total (M1, principle 2).
      notify('ok', result.status === 'succeeded' ? 'The check is done. The page shows the new results.' : `The check ${label('status', result.status).toLowerCase()}.`)
      refresh()
    } catch (error) {
      notify('error', errorMessage(error))
    } finally {
      setReconciling(false)
    }
  }

  if (authLoading && !me) {
    return (
      <div className="gate">
        <div className="gate-card">
          <div className="brand">
            <BrandMark />
            <div className="brand-text">
              <h1>
                <Wordmark name="Muster" />
              </h1>
              <p>Birthright access, verified end to end</p>
            </div>
          </div>
          <p className="gate-copy">Checking your session…</p>
        </div>
      </div>
    )
  }

  if (!me || needsAuth) {
    return (
      <LoginScreen
        error={authError}
        onAuthenticated={authenticated}
        onToken={handleToken}
      />
    )
  }

  const tenant = formatTenantName(
    me.tenant || overview.data?.tenant,
    me.tenant_name || overview.data?.tenant_name,
  )
  // Sidebar Tests badge matches PostureHero Failing count across access + leavers + risks.
  const openFindings = testsSummary.data?.failing ?? overview.data?.needs_action?.stuck ?? 0
  const lastRun = overview.data?.last_run ?? null
  const connectorCount = setup.data?.connectors ?? overview.data?.connectors ?? null
  const noConnector = connectorCount === 0
  const displayName = me.user.name || me.user.email
  const hasToken = getToken() !== null
  const activeTab: Tab =
    tab === 'connectors' && !can('connectors:read')
      ? 'findings'
      : tab

  /** Person profile: open a specific test pre-filtered to this user. */
  const openTestForPerson = (testId: string, person: PersonFilter) => {
    setPaneFor(null)
    setPaneId(null)
    setPersonFilter(person)
    setRcFocus(testId)
    setTab('findings')
  }

  const activeCommercialTab: CommercialSettingsTab | null =
    matchedCommercialTab &&
    (!matchedCommercialTab.permission || can(matchedCommercialTab.permission)) &&
    (!matchedCommercialTab.feature || hasFeature(matchedCommercialTab.feature))
      ? matchedCommercialTab
      : null
  const inSettings = SETTINGS_TABS.includes(activeTab) || activeCommercialTab !== null
  const checkedText = lastRun ? `Last tested ${formatRelative(lastRun.finished_at ?? lastRun.started_at)}` : 'Not tested yet'
  const signInOn = me?.auth_mode === 'team'
  const settingsTabs = SETTINGS_TABS.filter(
    (t) =>
      t === 'grace-periods' ||
      (t === 'baselines' && can('spec:read')) ||
      (t === 'api-tokens' && can('api_tokens:write')),
  )
  const openSettings = () => {
    setReturnTab(activeTab)
    setCommercialTabId(null)
    setTab(settingsTabs[0] ?? 'grace-periods')
  }
  /** A setup step's button: open the settings page that does it. */
  const openSetupTarget = (target: SetupTarget) => {
    setReturnTab(activeTab)
    setCommercialTabId(null)
    setTab(target)
  }
  const setupInfo = {
    connectors: connectorCount,
    passes: setup.data?.passes ?? null,
    openSetup: () => setTab('setup'),
  }

  const closeSettings = () => {
    const back = returnTab && !SETTINGS_TABS.includes(returnTab) ? returnTab : 'findings'
    setCommercialTabId(null)
    setBaselineEditId(null)
    setTab(back)
  }

  const page = activeCommercialTab
    ? { title: activeCommercialTab.title ?? activeCommercialTab.label, subtitle: activeCommercialTab.subtitle ?? '' }
    : { title: PAGES[activeTab].title, subtitle: PAGES[activeTab].subtitle }
  const rcOpen = Boolean(rcFocus) && (activeTab === 'findings' || activeTab === 'leaver-findings')
  const personOpen = Boolean(urlPerson) && activeTab === 'people'

  return (
    <CapabilitiesContext.Provider value={{ capabilities, hasFeature }}>
    <SetupContext.Provider value={setupInfo}>
      <div className="layout">
        <AppSidebar
          product={product}
          tenant={tenant}
          inSettings={inSettings}
          activeTab={activeTab}
          activeCommercialTab={activeCommercialTab?.id ?? null}
          can={can}
          hasFeature={hasFeature}
          signInOn={signInOn}
          setupData={setup.data}
          openFindings={openFindings}
          connectorsAttentionCount={can('connectors:read') ? connectorsAttentionCount : 0}
          displayName={displayName}
          me={me}
          hasToken={hasToken}
          theme={theme}
          setTheme={setTheme}
          onNavigate={(next) => {
            setCommercialTabId(null)
            setPersonFilter(null)
            setRcFocus(null)
            setPaneFor(null)
            setPaneId(null)
            setBaselineEditId(null)
            setTab(next)
          }}
          onNavigateCommercial={(next) => {
            setPersonFilter(null)
            setRcFocus(null)
            setPaneFor(null)
            setPaneId(null)
            setBaselineEditId(null)
            setCommercialTabId(next.id)
          }}
          closeSettings={closeSettings}
          openSettings={openSettings}
          setAccountOpen={setAccountOpen}
        />

        <main className="main">
          <header className="page-head">
            {/* On an issue page, user profile, or full-width baseline editor the detail title is the one H1 (M4, D6). */}
            {rcOpen || activeBaselineEditId || personOpen ? (
              <div />
            ) : (
              <div>
                <h1 className="page-title">{page.title}</h1>
                <p className="page-sub">{page.subtitle}</p>
              </div>
            )}
            {!rcOpen && (ISSUES.includes(activeTab) || activeTab === 'grants') && (
              <div className="page-actions">
                <span className="page-sync-time" title={overview.data?.cadence ? cadenceLine(overview.data.cadence) : undefined}>
                  {checkedText}
                </span>
                {noConnector && (
                  <span className="sr-only" id="reconcile-reason">
                    Connect the identity provider first.
                  </span>
                )}
                {can('reconcile:run') && (
                  <button
                    type="button"
                    className="btn small"
                    onClick={() => void runReconcile()}
                    disabled={reconciling || noConnector}
                    title={noConnector ? 'Connect the identity provider first.' : `Retest all · ${checkedText}`}
                    aria-describedby={noConnector ? 'reconcile-reason' : undefined}
                  >
                    {reconciling ? 'Retesting…' : 'Retest all'}
                  </button>
                )}
              </div>
            )}
            {activeTab === 'setup' && setup.data && setup.data.necessary_open === 0 && (
              <div className="page-actions">
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => {
                    pendingSearch.current = openFindings > 0 ? 'status=failing' : ''
                    setCommercialTabId(null)
                    setRcFocus(null)
                    setTab('findings')
                  }}
                >
                  {openFindings > 0
                    ? `Open ${openFindings} failing ${openFindings === 1 ? 'test' : 'tests'} →`
                    : 'Open tests →'}
                </button>
              </div>
            )}
          </header>

            {!inSettings && noConnector && activeTab !== 'setup' && activeTab !== 'connectors' && (
              <div className="no-connector" role="status">
                <div>
                  <strong>No integration is set up.</strong>
                  <span>
                    Muster reads nothing yet, so it shows no grants and no findings. Add the identity
                    provider first, then each app.
                  </span>
                </div>
                {can('connectors:read') ? (
                  <button type="button" className="btn primary small" onClick={() => setTab('connectors')}>
                    Open Integrations
                  </button>
                ) : (
                  <span className="list-sub">Ask an admin to add an integration.</span>
                )}
              </div>
            )}

            <AppPanels
              activeTab={activeTab}
              activeCommercialTab={activeCommercialTab}
              tenant={tenant}
              baselineEditId={activeBaselineEditId}
              setBaselineEditId={setBaselineEditId}
              version={version}
              me={me}
              signedIn={signedIn}
              signInOn={signInOn}
              noConnector={noConnector}
              setupData={setup.data}
              testsTotal={testsSummary.data?.total ?? null}
              overviewData={overview.data}
              rcFocus={rcFocus}
              typeFocus={activeTypeFocus}
              personFilter={personFilter}
              activePersonId={urlPerson}
              activePersonEntry={paneFor}
              pendingSearch={pendingSearch}
              can={can}
              hasFeature={hasFeature}
              refresh={refresh}
              notify={notify}
              setTab={setTab}
              setRcFocus={setRcFocus}
              setTypeFocus={setTypeFocus}
              setPersonFilter={setPersonFilter}
              setPaneFor={setPaneFor}
              onClosePerson={closePane}
              onOpenTestForPerson={openTestForPerson}
              openGrant={openGrant}
              openRootCause={openRootCause}
              openFindingType={openFindingType}
              openGracePeriods={openGracePeriods}
              openSetupTarget={openSetupTarget}
            />
        </main>
      </div>

      <GrantDrawer
        grantId={grantId}
        onClose={closeGrant}
        canWrite={can('findings:write')}
        onNotify={notify}
        onMutated={refresh}
        onOpenRootCause={(groupId, leaver) => {
          setGrantId(null)
          setPersonFilter(null)
          setRcFocus(groupId)
          setTab(leaver ? 'leaver-findings' : 'findings')
        }}
      />
      <AccountDrawer
        me={me}
        open={accountOpen}
        hasFeature={hasFeature}
        onClose={() => setAccountOpen(false)}
        onNotify={notify}
        onSignedOut={() => void signOut()}
        onMutated={() => void loadMe()}
      />
      <AppToast toaster={toaster} />
    </SetupContext.Provider>
    </CapabilitiesContext.Provider>
  )
}
