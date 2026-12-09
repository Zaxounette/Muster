import { expect, test } from '@playwright/test'
import { reconcile } from './helpers'

// These tests change one shared check on and off: one at a time.
test.describe.configure({ mode: 'serial' })

test('a test can be deactivated and activated in place on the Tests page', async ({ page }) => {
  await reconcile(page)
  await page.goto('/tests')
  const row = page.locator('tbody tr', { hasText: 'Members that no baseline expects' })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: 'Actions for Members that no baseline expects' }).click()
  await page.getByRole('menuitem', { name: 'Deactivate' }).click()
  await expect(page.getByText(/Open issues close on the next sync/).first()).toBeVisible()

  // Filter by Status: Deactivated (deactivated tests are hidden by default).
  await page.locator('.toolbar').getByRole('button', { name: /^Status\b/ }).click()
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
  await page.goto('/tests')
  await page.getByRole('link', { name: 'Baseline groups with external members' }).click()
  await expect(page).toHaveURL(/\/tests\/rc\//)
  // #84: no side rail and no orphan "About this test" sub-page link.
  await expect(page.locator('.rcp-rail')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'About this test' })).toHaveCount(0)

  // Evidence tab holds Rule logic + Run evidence table.
  await page.getByRole('tab', { name: 'Evidence' }).click()
  await expect(page.getByRole('heading', { name: 'Rule logic' })).toBeVisible()
  await expect(page.locator('dl').first()).toContainText('Definition updated')
  await expect(page.locator('dl').first()).toContainText('Google Workspace')
  await expect(page.locator('body')).not.toContainText('Demo data')
  await expect(page.getByRole('heading', { name: 'Run evidence' })).toBeVisible()

  // #88/#89: Results tab has Resource | Detail | Status (no broken /ac/groups/<email> link) and matching <h1>.
  await page.getByRole('tab', { name: 'Results' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Baseline groups with external members' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Detail' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Step' })).toHaveCount(0)
  await expect(page.locator('a[href*="/ac/groups/jo"]')).toHaveCount(0)
  await expect(page.getByText('External member', { exact: true })).toBeVisible()

  // #89: History tab shows open result count and Overdue on failing Risk tests.
  await page.getByRole('tab', { name: 'History' }).click()
  await expect(page.getByText('1 open result.')).toBeVisible()
  await expect(page.getByText('Overdue').first()).toBeVisible()

  // Breadcrumb goes back to Tests; Lifecycle filter has Active & Leavers (no Movers).
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Tests' }).click()
  await expect(page).toHaveURL(/\/tests$/)
  await page.getByRole('button', { name: /^Lifecycle\b/ }).click()
  await expect(page.getByRole('option', { name: /^Active/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /^Leavers/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /Mover/i })).toHaveCount(0)
  await page.keyboard.press('Escape')
})

test('a root cause shows its issue summary on Results and full logic on Evidence', async ({ page }) => {
  await reconcile(page)
  const groups = (await (await page.request.get('/api/v1/finding-groups')).json()).groups
  const push = groups.find((g: { kind: string }) => g.kind === 'systemic')

  await page.goto(`/tests/rc/${push.id}`)
  await expect(page.locator('.results-attn-head')).toContainText(/need(s)? attention/)
  await page.getByRole('button', { name: /How to fix/ }).click()
  await expect(page.getByRole('dialog', { name: 'How to fix' })).toBeVisible()
  await page.getByRole('dialog', { name: 'How to fix' }).getByRole('button', { name: 'Close' }).first().click()
  await expect(page.getByRole('dialog', { name: 'How to fix' })).toHaveCount(0)
  await expect(page.locator('.rcp-rail')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'About this test' })).toHaveCount(0)

  // Evidence tab has clickable run evidence rows.
  await page.getByRole('tab', { name: 'Evidence' }).click()
  await expect(page.getByRole('heading', { name: 'Run evidence' })).toBeVisible()
})
