import { expect, test } from '@playwright/test'
import { expectEnglishTimes, nav, product, reconcile } from './helpers'

test.beforeAll(async ({ request }) => {
  // The synthetic history seeds the IdP's push-failure events after the
  // first pass; the second pass uses them.
  const response = await request.post('/api/v1/reconcile')
  expect(response.ok()).toBeTruthy()
})

test('overview loads, in English with a French browser', async ({ page }) => {
  await page.goto('/ui/')
  await product(page, 'Baseline Watch')
  await expect(page.getByRole('heading', { name: 'Home' })).toBeVisible()
  await expect(page.getByText('No integration is set up.')).toHaveCount(0)
  await expectEnglishTimes(page)
})

test('a push failure reported by the IdP is the root cause, with its reason', async ({ page }) => {
  await page.goto('/ui/')
  await product(page, 'Baseline Watch')
  await nav(page, 'Findings')
  const cause = page.locator('tbody tr').getByRole('link', { name: 'Push failed' }).first()
  await expect(cause).toBeVisible()
  await cause.click()
  // Okta's own reason is part of what happened, not hidden evidence.
  await expect(page.locator('.rcp-summary')).toContainText('Okta says:')
  await expectEnglishTimes(page)
})

test('a mover: old access, and the add-to-baseline disclosure', async ({ page }) => {
  await page.goto('/ui/')
  await product(page, 'Baseline Watch')
  await nav(page, 'People')
  await page.getByRole('button', { name: 'Moved recently' }).click()
  await expect(page.getByText('Nora Becker').first()).toBeVisible()

  await nav(page, 'Mover issues')
  const cause = page.locator('tbody tr', { hasText: 'previous baseline' }).getByRole('link', { name: 'Access not removed' }).first()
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

test('the people directory, the person pane and Open findings', async ({ page }) => {
  await reconcile(page)
  await page.goto('/ui/')
  await product(page, 'Baseline Watch')
  await nav(page, 'People')
  await page.getByRole('searchbox', { name: 'Search users' }).fill('dan')
  await page.getByRole('button', { name: /Dan Reyes/ }).click()

  const pane = page.getByRole('dialog')
  await expect(pane.getByText('dan.reyes@acme.test')).toBeVisible()
  // M8 (P5): access first; accounts, attributes and groups are folded.
  await expect(pane.getByRole('heading', { name: /^Access · \d+/ })).toBeVisible()
  await pane.getByText('Accounts, attributes and groups').click()
  await pane.getByRole('radio', { name: 'Slack' }).click()
  await expect(pane.getByText('Time zone')).toBeVisible()
  await expect(pane.getByText('@emea-oncall')).toBeVisible()
  await pane.getByRole('button', { name: /Open issues/ }).click()

  await expect(page.getByText(/Findings for\s*Dan Reyes/)).toBeVisible()
  await page.getByRole('button', { name: 'Show everyone' }).click()
  await expect(page.getByText(/Findings for\s*Dan Reyes/)).toHaveCount(0)
})
