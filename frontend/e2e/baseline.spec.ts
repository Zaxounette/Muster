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
  // Generic summary in What happened; resource-specific details live in Evaluated users.
  await expect(page.locator('.rcp-summary')).toContainText(/failed to push this group|did not push this group/)
  await expectEnglishTimes(page)
})

test('old baseline access opens the add-to-baseline disclosure', async ({ page }) => {
  await page.goto('/people')
  // EPIC #99: Moved recently button and Mover tags are retired.
  await expect(page.getByRole('button', { name: 'Moved recently' })).toHaveCount(0)
  await page.getByRole('searchbox', { name: 'Search users' }).fill('Nora Becker')
  await expect(page.getByText('Nora Becker').first()).toBeVisible()

  await nav(page, 'Findings')
  await page.getByRole('searchbox', { name: 'Search tests' }).fill('Nora')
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

test('the people directory, the person pane (2-col Access table) and per-row test navigation', async ({ page }) => {
  await reconcile(page)
  await page.goto('/people')
  // EPIC #99: 3-column table (User | Accounts | Status)
  await expect(page.getByRole('columnheader', { name: 'User' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Accounts' })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Status' })).toBeVisible()

  await page.getByRole('searchbox', { name: 'Search users' }).fill('dan')
  await page.getByRole('button', { name: /Dan Reyes/ }).click()

  const pane = page.getByRole('dialog')
  await expect(pane.getByText('dan.reyes@acme.test')).toBeVisible()
  // EPIC #99: top "Open issues" button is removed; 2-col Access table (Resource | Status).
  await expect(pane.getByRole('button', { name: /Open issues/ })).toHaveCount(0)
  await expect(pane.getByRole('heading', { name: /^Access · \d+/ })).toBeVisible()
  await expect(pane.locator('table.person-access thead th')).toHaveText(['Resource', 'Status'])

  await pane.getByText('Accounts, attributes and groups').click()
  await pane.getByRole('radio', { name: 'Slack' }).click()
  await expect(pane.getByText('Time zone')).toBeVisible()
  await expect(pane.getByText('@emea-oncall')).toBeVisible()

  // Clicking a failing/issue status pill in the Access table navigates directly to /tests/rc/<id>.
  const statusLink = pane.locator('table.person-access tbody td:nth-child(2) button').first()
  if ((await statusLink.count()) > 0) {
    await statusLink.click()
    await expect(page).toHaveURL(/\/tests\/rc\//)
  }
})
