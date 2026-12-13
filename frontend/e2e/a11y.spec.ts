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
  ['/tests', 'tbody tr'],
  ['/tests?lifecycle=leavers', '.page-title'],
  ['/people', '.page-title'],
  ['/people?show=left', '.person-tr'],
  ['/access', 'table'],
  ['/reports', '.page-title'],
  ['/integrations', '.page-title'],
  ['/settings/grace-periods', '.gp-inspector'],
  ['/tests/rc/access:active:workspace', '.rcp-title'],
  ['/settings/api-tokens', '.tokens-page'],
]

for (const [url, ready] of PAGES) {
  test(`axe: ${url}`, async ({ page }) => {
    await audit(page, url, ready)
  })
}

test('axe: the person page', async ({ page }) => {
  await audit(page, '/people/u-crusher', '.person-access')
})

test('axe: an issue page', async ({ page }) => {
  const groups = (await (await page.request.get('/api/v1/finding-groups')).json()).groups
  await audit(page, `/tests/rc/${groups[0].id}`, '.rcp-title')
})

test('axe: the baseline editor with the attribute picker open (#61)', async ({ page }) => {
  await page.goto('/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines\/new$/)
  await page.getByRole('button', { name: '+ Start from scratch' }).click()
  await expect(page.getByRole('heading', { name: 'Who matches' })).toBeVisible()
  await page.getByRole('combobox', { name: 'Attribute 1' }).fill('dep')
  await expect(page.getByRole('option', { name: 'department' })).toBeVisible()
  await page.waitForTimeout(400)
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = result.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`)
  expect(found).toEqual([])
})

test('axe: open FilterMenu popover on /tests (#64)', async ({ page }) => {
  await page.goto('/tests')
  await expect(page.locator('tbody tr').first()).toBeVisible()
  await page.locator('.toolbar').getByRole('button', { name: /^Status/ }).click()
  await expect(page.getByRole('listbox')).toBeVisible()
  await page.waitForTimeout(300)
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const found = result.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`)
  expect(found).toEqual([])
})

test('axe: dark theme has zero WCAG 2.1 AA violations on /tests and /people (#66)', async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem('muster_theme', 'dark')
    document.documentElement.dataset.theme = 'dark'
  })
  await audit(page, '/tests', 'tbody tr')
  await audit(page, '/people', '.person-tr')
})
