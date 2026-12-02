import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { reconcile } from './helpers'

// T9: axe (WCAG 2.1 A and AA) on each page, the person page and an issue page.

async function audit(page: Page, url: string, ready: string) {
  await page.goto(url)
  await expect(page.locator(ready).first()).toBeVisible()
  // Let entry animations settle (the view switch's indicator moves in).
  await page.waitForTimeout(600)
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = result.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`)
  expect(found, `${url}`).toEqual([])
}

test.beforeEach(async ({ page }) => {
  await reconcile(page)
})

const PAGES: [string, string][] = [
  ['/ui/home', '.page-title'],
  ['/ui/tests', 'tbody tr'],
  ['/ui/tests?lifecycle=leavers', '.page-title'],
  ['/ui/people', '.page-title'],
  ['/ui/people?show=left', '.person-tr'],
  ['/ui/access', 'table'],
  ['/ui/reports', '.page-title'],
  ['/ui/settings/integrations', '.connector-card'],
  ['/ui/settings/checks/unexplained_member', '.rcp-title'],
  ['/ui/settings/api-tokens', '.tokens-page'],
]

for (const [url, ready] of PAGES) {
  test(`axe: ${url}`, async ({ page }) => {
    await audit(page, url, ready)
  })
}

test('axe: the person page', async ({ page }) => {
  await audit(page, '/ui/people/u-nora', '.person-access')
})

test('axe: an issue page', async ({ page }) => {
  const groups = (await (await page.request.get('/api/v1/finding-groups')).json()).groups
  await audit(page, `/ui/tests/rc/${groups[0].id}`, '.rcp-title')
})

test('axe: the baseline editor with the attribute picker open (#61)', async ({ page }) => {
  await page.goto('/ui/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  await expect(page.locator('.bl-attr-status')).toContainText('profile schema')
  await page.getByRole('combobox', { name: 'Attribute 1' }).fill('dep')
  await expect(page.getByRole('option', { name: 'department' })).toBeVisible()
  await page.waitForTimeout(400)
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = result.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`)
  expect(found).toEqual([])
})

test('axe: open FilterMenu popover on /ui/tests (#64)', async ({ page }) => {
  await page.goto('/ui/tests')
  await expect(page.locator('tbody tr').first()).toBeVisible()
  await page.getByRole('button', { name: /^Status/ }).click()
  await expect(page.getByRole('listbox')).toBeVisible()
  await page.waitForTimeout(300)
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = result.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`)
  expect(found).toEqual([])
})

test('axe: dark theme has zero WCAG 2.1 AA violations on /ui/ and /ui/tests (#66)', async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem('muster_theme', 'dark')
    document.documentElement.dataset.theme = 'dark'
  })
  await audit(page, '/ui/home', '.page-title')
  await audit(page, '/ui/tests', 'tbody tr')
})
