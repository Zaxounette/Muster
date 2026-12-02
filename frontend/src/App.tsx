import { setIdpName } from './idp'
import { subjectFromQuery, subjectParam } from './subject'
import { useCallback, useEffect, useState, useRef } from 'react'
import { NAVIGATE_EVENT, VIEW_KEYS, buildCommercialPath, buildPath, normalizeLegacyUrl, parseRoute, viewQuery } from './router'
import type { RoutePage } from './router'
import { getSettingsTabs } from './extensions'
import type { CommercialSettingsTab } from './extensions'
import { createToaster } from '@ui-sdk/react/toast'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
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
import { PersonDrawer } from './components/PersonDrawer'
import { AppToast } from './components/Toast'
import { formatRelative } from './format'
import { useOverview, useSetup } from './hooks'
import { label } from './labels'
import type { Capabilities, Me, PersonEntry, PersonFilter, Product } from './types'

export default function App() {
  // M8: an old URL becomes its new form once on mount.
  useEffect(() => {
    normalizeLegacyUrl()
  }, [])
  // The URL is the source of the page: /ui/<product>/<page>, see router.ts.
  const [tab, setTab] = useState<Tab>(() => {
    const route = parseRoute(window.location.pathname)
    if (route.page) return route.page as Tab
    return 'overview'
  })
  const [commercialTabId, setCommercialTabId] = useState<string | null>(
    () => parseRoute(window.location.pathname).commercialTab ?? null,
  )
  const [urlSearch, setUrlSearch] = useState(() => window.location.search)
  const product: Product = 'baseline'
  // An open root cause (/findings/rc/<id>) and a person waiting for the pane (/people/<id>).
  const [rcFocus, setRcFocus] = useState<string | null>(() => parseRoute(window.location.pathname).rc)
  const [typeFocus, setTypeFocus] = useState<string | null>(() => parseRoute(window.location.pathname).typeId ?? null)
  // A finding type's page belongs to Settings > Finding types: leaving it ignores the type.
  const activeTypeFocus = tab === 'finding-types' ? typeFocus : null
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
  const [toaster] = useState(() => createToaster())

  const authReady = !authLoading && !needsAuth

  const [lifecycleCounts, setLifecycleCounts] = useState<Record<string, number> | null>(null)
  const overview = useOverview(version, 'baseline', authReady)
  useEffect(() => {
    if (!authReady) return
    const controller = new AbortController()
    api
      .findingGroups({ status: 'open', product: 'all' as Product, issues: 'breaks' }, controller.signal)
      .then((body) => {
        if (!controller.signal.aborted) setLifecycleCounts(body.lifecycles ?? null)
      })
      .catch(() => undefined)
    return () => {
      controller.abort()
    }
  }, [version, authReady])
  // M12: leaver counts come with the lifecycle counts (one fetch); no second overview.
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
      : buildPath(product, urlPage, rcFocus, urlPerson, activeTypeFocus).split('?')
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
              (urlPage === 'grants' && ['movers', 'leavers'].includes(params.get(key) ?? '')))) ||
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
  }, [product, urlPage, rcFocus, urlPerson, grantId, personFilter, activeTypeFocus, matchedCommercialTab])

  // URL -> state: Back, Forward, and in-app URL parameter updates.
  useEffect(() => {
    const syncFromUrl = () => {
      setUrlSearch(window.location.search)
      const route = parseRoute(window.location.pathname, window.location.search)
      const query = new URLSearchParams(window.location.search)
      setTab((route.page as Tab | null) ?? 'overview')
      setCommercialTabId(route.commercialTab ?? null)
      setRcFocus(route.rc)
      setTypeFocus(route.typeId ?? null)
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

  const tenant = me.tenant || overview.data?.tenant || 'tenant'
  // M2: the badge is the breaks past the SLA, the same number as Needs action.
  const openFindings = overview.data?.needs_action?.stuck ?? 0
  const lastRun = overview.data?.last_run ?? null
  const connectorCount = setup.data?.connectors ?? overview.data?.connectors ?? null
  const noConnector = connectorCount === 0
  const displayName = me.user.name || me.user.email
  const hasToken = getToken() !== null
  const activeTab: Tab =
    tab === 'connectors' && !can('connectors:read')
      ? 'overview'
      : tab

  /** Users directory: open the tests filtered to this user. */
  const openPerson = (person: PersonEntry) => {
    setPersonFilter({
      id: person.person_id,
      name: person.name,
      email: person.email,
      notInIdp: person.flags.includes('not_in_idp'),
    })
    setTab(person.product === 'leavers' ? 'leaver-findings' : 'findings')
    setRcFocus(null)
    setPaneFor(null)
    setPaneId(null)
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
      (t === 'connectors' && can('connectors:read')) ||
      (t === 'baselines' && can('spec:read')) ||
      (t === 'api-tokens' && can('api_tokens:write')),
  )
  const openSettings = () => {
    setReturnTab(activeTab)
    setCommercialTabId(null)
    setTab(settingsTabs[0] ?? 'connectors')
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
    const back = returnTab && !SETTINGS_TABS.includes(returnTab) ? returnTab : 'overview'
    setCommercialTabId(null)
    setTab(back)
  }

  const page = activeCommercialTab
    ? { title: activeCommercialTab.title ?? activeCommercialTab.label, subtitle: activeCommercialTab.subtitle ?? '' }
    : { title: PAGES[activeTab].title, subtitle: PAGES[activeTab].subtitle }
  /** Open a view: its tab and the query that selects it (lifecycle, view). */
  const openView = (next: Tab, params: Record<string, string | null> = {}) => {
    const query = new URLSearchParams(window.location.search)
    for (const [k, v] of Object.entries(params)) {
      if (v) query.set(k, v)
      else query.delete(k)
    }
    const search = query.toString()
    window.history.replaceState(window.history.state, '', window.location.pathname + (search ? `?${search}` : ''))
    window.dispatchEvent(new Event(NAVIGATE_EVENT))
    setRcFocus(null)
    setTab(next)
  }
  const lifecycleParam = new URLSearchParams(urlSearch).get('lifecycle')
  const count = (key: string) => (lifecycleCounts ? ` · ${lifecycleCounts[key] ?? 0}` : '')
  /** M8: the view switch of a page: Issues and Access by lifecycle, People, Reports, Routing. */
  const views: { label: string; value: string; options: { value: string; label: string; open: () => void }[] } | null =
    ISSUES.includes(activeTab) && !rcFocus
      ? {
          label: 'Lifecycle',
          value: activeTab === 'leaver-findings' ? 'leavers' : lifecycleParam === 'movers' ? 'movers' : 'active',
          options: [
            { value: 'active', label: `Active${count('active')}`, open: () => openView('findings', { lifecycle: null }) },
            { value: 'movers', label: `Movers${count('mover')}`, open: () => openView('findings', { lifecycle: 'movers' }) },
            { value: 'leavers', label: `Leavers${count('leaver')}`, open: () => openView('leaver-findings', { lifecycle: 'leavers' }) },
          ],
        }
      : null
  const rcOpen = Boolean(rcFocus) && (activeTab === 'findings' || activeTab === 'leaver-findings')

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
          displayName={displayName}
          me={me}
          hasToken={hasToken}
          onNavigate={(next) => {
            setCommercialTabId(null)
            setPersonFilter(null)
            setRcFocus(null)
            setTab(next)
          }}
          onNavigateCommercial={(next) => {
            setPersonFilter(null)
            setRcFocus(null)
            setCommercialTabId(next.id)
          }}
          closeSettings={closeSettings}
          openSettings={openSettings}
          setAccountOpen={setAccountOpen}
        />

        <main className="main">
          <header className="page-head">
            {/* On an issue page the issue title is the one H1 (M4, D6). */}
            {rcOpen ? (
              <div />
            ) : (
              <div>
                <h1 className="page-title">{page.title}</h1>
                <p className="page-sub">{page.subtitle}</p>
              </div>
            )}
            {!rcOpen && (activeTab === 'overview' || ISSUES.includes(activeTab) || activeTab === 'grants') && (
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
          </header>

            {!inSettings && noConnector && activeTab !== 'overview' && activeTab !== 'setup' && (
              <div className="no-connector" role="status">
                <div>
                  <strong>No integration is set up.</strong>
                  <span>
                    Muster reads nothing yet, so it shows no grants and no findings. Add the identity
                    provider first, then each app.
                  </span>
                </div>
                {settingsTabs.includes('connectors') ? (
                  <button type="button" className="btn primary small" onClick={openSettings}>
                    Open Integrations
                  </button>
                ) : (
                  <span className="list-sub">Ask an admin to add an integration.</span>
                )}
              </div>
            )}

            {views && (
              <SegmentedControl
                aria-label={views.label}
                className="seg view-switch"
                value={views.value}
                onValueChange={(next) => {
                  views.options.find((o) => o.value === next)?.open()
                }}
              >
                <SegmentedControlIndicator className="seg-indicator" />
                {views.options.map((o) => (
                  <SegmentedControlItem key={o.value} value={o.value} className="seg-item">
                    {o.label}
                  </SegmentedControlItem>
                ))}
              </SegmentedControl>
            )}
            <AppPanels
              activeTab={activeTab}
              activeCommercialTab={activeCommercialTab}
              tenant={tenant}
              version={version}
              me={me}
              signedIn={signedIn}
              signInOn={signInOn}
              noConnector={noConnector}
              setupData={setup.data}
              overviewData={overview.data}
              overviewLoading={overview.loading}
              overviewError={overview.error}
              rcFocus={rcFocus}
              typeFocus={activeTypeFocus}
              personFilter={personFilter}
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
              openGrant={openGrant}
              openRootCause={openRootCause}
              openFindingType={openFindingType}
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
      <PersonDrawer
        key={paneFor?.key ?? 'none'}
        person={paneFor}
        onClose={closePane}
        onOpenFindings={openPerson}
        onOpenGrant={openGrant}
        onOpenIssue={(id) => {
          closePane()
          openRootCause('baseline', id)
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
