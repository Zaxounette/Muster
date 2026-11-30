import { expect, test } from '@playwright/test'

// Connectors, people and dialogs (design critique, Later 15).

test('connector fields have labels, and an off connector has one status', async ({ page }) => {
  await page.goto('/ui/settings/connectors')
  // M10 (P8): no KPI cards; each connection card says its own state.
  await expect(page.locator('.stat-card')).toHaveCount(0)
  const okta = page.locator('.connector-card', { hasText: 'Okta directory' })
  await expect(okta).toContainText('Requires Org URL')
  await okta.getByRole('button', { name: /^Connect/ }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByText('Org URL', { exact: true })).toBeVisible()
  await expect(drawer.getByText('MUSTER_OKTA_ORG_URL')).toBeVisible()
  await expect(drawer.getByRole('textbox', { name: 'Org URL' })).toBeVisible()
  // One status at the top, not one on each capability.
  await expect(drawer.getByText('Not connected')).toHaveCount(1)
})

test('the person pane shows one section for each tool, with labels', async ({ page }) => {
  await page.goto('/ui/baseline/people/u-maya')
  const pane = page.getByRole('dialog')
  await pane.getByText('Accounts, attributes and groups').click()
  await expect(pane.locator('.pane-tool-block').first()).toBeVisible()
  expect(await pane.locator('.pane-tool-block').count()).toBeGreaterThan(1)
  // "jobLevel" reads as "Job level", with the key as secondary text.
  await expect(pane.getByText('Job level')).toBeVisible()
  await expect(pane.getByText('jobLevel', { exact: true })).toBeVisible()
  await expect(pane.getByText(/Okta: Active/)).toBeVisible()
})
