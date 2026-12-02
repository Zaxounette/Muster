import { expect, type Page } from '@playwright/test'

/** Run one full pass, so findings that need two passes (push failures) are there. */
export async function reconcile(page: Page) {
  const response = await page.request.post('/api/v1/reconcile')
  expect(response.ok(), await response.text()).toBeTruthy()
}

/** M12: one product. The old product switch is gone; the lifecycle is a view. */
export async function product(_page: Page, _name: 'Baseline Watch' | 'Leavers Watch') {
  // Nothing to switch: every page shows every lifecycle through its own view switch.
}

/**
 * Open a page or a view by its name (M8: six pages). Old names map to the
 * page and view that replaced them, so the tests read the same.
 */
const VIEWS: Record<string, [page: string, view?: string]> = {
  Overview: ['Home'],
  Findings: ['Tests', 'Active'],
  'Mover issues': ['Tests', 'Movers'],
  'Retained access': ['Tests', 'Leavers'],
  Grants: ['Access'],
  Movers: ['People', 'Moved'],
  Exits: ['People', 'Left'],
  Coverage: ['Reports'],
  Connectors: ['Integrations'],
  Integrations: ['Integrations'],
  'Finding types': ['Tests'],
}
const SETTINGS_VIEWS = new Set(['Connectors', 'Integrations', 'Baselines', 'API tokens', 'Finding types', 'Users'])

export async function nav(page: Page, name: string) {
  const [target, view] = VIEWS[name] ?? [name]
  if (SETTINGS_VIEWS.has(name)) {
    const settingsBtn = page.getByRole('button', { name: 'Settings' })
    if ((await settingsBtn.count()) > 0) await settingsBtn.click()
  } else {
    const backBtn = page.getByRole('button', { name: 'Back to Muster' })
    if ((await backBtn.count()) > 0) await backBtn.click()
  }
  await page.locator('aside.sidebar nav').getByRole('link', { name: new RegExp(`^${target}`) }).click()
  if (view) await page.getByRole('radio', { name: new RegExp(`^${view}`) }).click()
}

/** All product text is STE English, in every browser language. */
export async function expectEnglishTimes(page: Page) {
  const text = await page.locator('body').innerText()
  expect(text).not.toMatch(/il y a|à l'instant|hier|demain/)
}
