import { expect, test } from '@playwright/test'
import { expectEnglishTimes, nav, product, reconcile } from './helpers'

test.beforeAll(async ({ request }) => {
  // The synthetic history seeds the IdP's push-failure events after the
  // first pass; the second pass uses them.
  const response = await request.post('/api/v1/reconcile')
  expect(response.ok()).toBeTruthy()
})

test('landing page loads at /tests, in English with a French browser', async ({ page }) => {
  await page.goto('/')
  await product(page, 'Baseline Watch')
  await expect(page).toHaveURL(/\/tests$/)
  await expect(page.getByRole('heading', { name: 'Tests', level: 1 })).toBeVisible()
  await expect(page.getByText('No integration is set up.')).toHaveCount(0)
  await expectEnglishTimes(page)
})

test('a push failure reported by the IdP is the root cause, with its reason', async ({ page }) => {
  await page.goto('/tests')
  const cause = page.locator('tbody tr').getByRole('link', { name: 'Push failed' }).first()
  await expect(cause).toBeVisible()
  await cause.click()
  // Concise test description below H1, attention bar + How to fix drawer on Results.
  await expect(page.locator('.rcp-subtitle')).toBeVisible()
  await expect(page.locator('.results-attn-head')).toContainText(/need(s)? attention/)
  await page.getByRole('button', { name: /How to fix/ }).click()
  await expect(page.getByRole('dialog', { name: 'How to fix' })).toBeVisible()
  await page.getByRole('dialog', { name: 'How to fix' }).getByRole('button', { name: 'Close' }).first().click()
  await expectEnglishTimes(page)
})

test('old baseline access opens the add-to-baseline disclosure', async ({ page }) => {
  await page.goto('/people')
  // EPIC #99: Moved recently button and Mover tags are retired.
  await expect(page.getByRole('button', { name: 'Moved recently' })).toHaveCount(0)
  await page.getByRole('searchbox', { name: 'Search users' }).fill('Beverly Crusher')
  await expect(page.getByText('Beverly Crusher').first()).toBeVisible()

  await nav(page, 'Findings')
  await page.getByRole('searchbox', { name: 'Search tests' }).fill('Beverly')
  const cause = page.locator('tbody tr').getByRole('link', { name: 'Access not removed' }).first()
  await cause.click()
  // Add to baseline is in the More menu of the root cause page.
  await page.getByRole('button', { name: 'More' }).click()
  await page.getByRole('menuitem', { name: 'Add to baseline' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Add this access to a baseline')).toBeVisible()
  // Full disclosure before any change: the YAML, who gets the access, and the
  // findings the change would open.
  await expect(dialog.getByText('The change')).toBeVisible()
  await expect(dialog.getByText(/After you add this · \d+ new finding/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
})

test('the people directory, full-page user profile (Concept A) and pre-filtered test navigation', async ({ page }) => {
  await reconcile(page)
  await page.goto('/people')
  // EPIC #99: 3-column table (User | Accounts | Status)
  await expect(page.getByRole('columnheader', { name: 'User' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Accounts' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Status' })).toBeVisible()

  await page.getByRole('searchbox', { name: 'Search users' }).fill('geordi')
  await page.getByRole('button', { name: /Geordi La Forge/ }).click()

  await expect(page).toHaveURL(/\/people\/u-geordi$/)
  const profile = page.locator('.person-page')
  await expect(profile.getByRole('heading', { level: 1, name: 'Geordi La Forge' })).toBeVisible()
  await expect(profile.getByText('geordi.laforge@acme.test')).toBeVisible()
  await expect(profile.locator('table.person-access-table thead th')).toHaveText([
    'Integration / Resource',
    'Resource type',
    'Granted by',
    'Status',
  ])

  // Attributes tab shows humanized attributes across integrations.
  await profile.getByRole('tab', { name: /Attributes/ }).click()
  await profile.getByRole('button', { name: 'Slack', exact: true }).click()
  await expect(profile.getByText('Time zone')).toBeVisible()

  // Accounts tab shows linked accounts with Privilege & Status columns.
  await profile.getByRole('tab', { name: /Accounts/ }).click()
  await expect(profile.getByRole('columnheader', { name: 'Privilege' })).toBeVisible()
  await expect(profile.getByRole('columnheader', { name: 'Last sign-in' })).toBeVisible()

  // Access & groups tab: clicking any resource row navigates directly to its pre-filtered Test Detail page (no email in URL).
  await profile.getByRole('tab', { name: /Access & groups/ }).click()
  const firstResource = profile.locator('tr.person-resource-row').first()
  await expect(firstResource).toBeVisible()
  await firstResource.click()
  await expect(page).toHaveURL(/\/tests\/rc\/[^?]+\?person=u-geordi/)
  await expect(page.url()).not.toContain('@')
  const searchBox = page.getByRole('searchbox', { name: 'Filter evaluated users' })
  await expect(searchBox).toHaveValue(/geordi\.laforge@acme\.test/i)
})
