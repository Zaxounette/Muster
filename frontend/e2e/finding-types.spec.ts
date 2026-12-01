import { expect, test } from '@playwright/test'
import { reconcile } from './helpers'

// These tests change one shared check on and off: one at a time.
test.describe.configure({ mode: 'serial' })

test('a test can be deactivated and activated in place on the Tests page', async ({ page }) => {
  await reconcile(page)
  await page.goto('/ui/tests')
  const row = page.locator('.check-row', { hasText: 'Members that no baseline expects' })
  const on = row.getByRole('switch', { name: 'Members that no baseline expects active' })
  await expect(on).toBeChecked()
  await on.click()
  await expect(page.getByText(/Open issues close on the next sync/).first()).toBeVisible()
  await expect(row.getByText('Deactivated', { exact: true })).toBeVisible()

  // Filter by Test status: Deactivated.
  await page.getByRole('button', { name: /^Test status/ }).click()
  await page.getByRole('option', { name: /Deactivated/ }).click()
  await page.keyboard.press('Escape')
  await expect(row).toBeVisible()

  // Clear filters, then reactivate it.
  await page.locator('.checks').getByRole('button', { name: 'Clear filters' }).click()
  await on.click()
  await expect(on).toBeChecked()

  // Filter by Integration: Google Workspace.
  await page.getByRole('button', { name: /^Integration/ }).click()
  await page.getByRole('option', { name: /Google Workspace/ }).click()
  await page.keyboard.press('Escape')
  await expect(page.locator('.checks .check-row').first()).toBeVisible()
})

test('a test opens its own page with everything about the type', async ({ page }) => {
  await reconcile(page)
  await page.goto('/ui/tests')
  await page.getByRole('link', { name: 'Baseline groups with external members' }).click()
  await expect(page).toHaveURL(/\/ui\/settings\/checks\/group_external_members$/)
  await expect(page.getByRole('heading', { name: 'What it means' })).toBeVisible()
  await expect(page.getByText('Recommended fix')).toBeVisible()
  const details = page.locator('.rcp-dl')
  await expect(details).toContainText('Definition last updated')
  await expect(details).toContainText('Google Workspace')
  // The breadcrumb goes back to Tests; an access kind has a page too.
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Tests' }).click()
  await expect(page).toHaveURL(/\/ui\/tests$/)
  await page.getByRole('link', { name: 'Access after the exit' }).click()
  await expect(page.locator('.rcp-dl')).toContainText('Muster (core catalog)')
})

test('a root cause shows its finding type exactly as the type page does, then its own details', async ({ page }) => {
  await reconcile(page)
  const groups = (await (await page.request.get('/api/v1/finding-groups')).json()).groups
  const push = groups.find((g: { kind: string }) => g.kind === 'systemic')
  const type = await (await page.request.get('/api/v1/finding-types/systemic')).json()

  await page.goto(`/ui/issues/rc/${push.id}`)
  // M4: one card about this issue; the type's own words are behind "About this test".
  const card = page.locator('.rcp-issue')
  await expect(card).toContainText('Okta says:')
  await expect(card).not.toContainText(type.description)
  await expect(page.locator('.rcp-type')).toHaveCount(0)

  await card.getByRole('link', { name: 'About this test' }).click()
  await expect(page).toHaveURL(/\/ui\/settings\/checks\/systemic$/)
})
