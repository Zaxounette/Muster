import { expect, test } from '@playwright/test'
import { reconcile } from './helpers'

// These tests change one shared check on and off: one at a time.
test.describe.configure({ mode: 'serial' })

test('a test can be deactivated and activated in place on the Tests page', async ({ page }) => {
  await reconcile(page)
  await page.goto('/ui/tests')
  const row = page.locator('tbody tr', { hasText: 'Members that no baseline expects' })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Actions for Members that no baseline expects' }).click()
  await page.getByRole('menuitem', { name: 'Deactivate' }).click()
  await expect(page.getByText(/Open issues close on the next sync/).first()).toBeVisible()

  // Filter by Status: Deactivated (deactivated tests are hidden by default).
  await page.getByRole('button', { name: /^Status\b/ }).click()
  await page.getByRole('option', { name: /Deactivated/ }).click()
  await page.keyboard.press('Escape')
  await expect(row).toBeVisible()
  await expect(row.getByText('Deactivated', { exact: true })).toBeVisible()

  // Reactivate it while Deactivated is shown, then clear filters.
  await row.getByRole('button', { name: 'Actions for Members that no baseline expects' }).click()
  await page.getByRole('menuitem', { name: 'Activate' }).click()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(row).toBeVisible()
  await expect(row.getByText('Deactivated', { exact: true })).toHaveCount(0)

  // Filter by App: Google Workspace.
  await page.getByRole('button', { name: /^App\b/ }).click()
  await page.getByRole('option', { name: /Google Workspace/ }).click()
  await page.keyboard.press('Escape')
  await expect(page.locator('tbody tr').first()).toBeVisible()
})

test('a test opens full-width Test Detail with Results, Evidence, and History tabs', async ({ page }) => {
  await reconcile(page)
  await page.goto('/ui/tests')
  await page.getByRole('link', { name: 'Baseline groups with external members' }).click()
  await expect(page).toHaveURL(/\/ui\/tests\/rc\//)
  // #84: no side rail and no orphan "About this test" sub-page link.
  await expect(page.locator('.rcp-rail')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'About this test' })).toHaveCount(0)

  // Evidence tab holds Rule logic + Run evidence table.
  await page.getByRole('tab', { name: 'Evidence' }).click()
  await expect(page.getByRole('heading', { name: 'Rule logic' })).toBeVisible()
  await expect(page.locator('dl').first()).toContainText('Definition updated')
  await expect(page.locator('dl').first()).toContainText('Google Workspace')
  await expect(page.getByRole('heading', { name: 'Run evidence' })).toBeVisible()

  // Breadcrumb goes back to Tests.
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Tests' }).click()
  await expect(page).toHaveURL(/\/ui\/tests$/)
})

test('a root cause shows its issue summary on Results and full logic on Evidence', async ({ page }) => {
  await reconcile(page)
  const groups = (await (await page.request.get('/api/v1/finding-groups')).json()).groups
  const push = groups.find((g: { kind: string }) => g.kind === 'systemic')

  await page.goto(`/ui/issues/rc/${push.id}`)
  const card = page.locator('.rcp-issue')
  await expect(card).toContainText('What happened')
  await expect(card).toContainText('How to fix')
  await expect(page.locator('.rcp-rail')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'About this test' })).toHaveCount(0)

  // Evidence tab has clickable run evidence rows.
  await page.getByRole('tab', { name: 'Evidence' }).click()
  await expect(page.getByRole('heading', { name: 'Run evidence' })).toBeVisible()
})
