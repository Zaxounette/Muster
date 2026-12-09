import { expect, test } from '@playwright/test'

// Connectors, people and dialogs (design critique, Later 15).

test('connector fields have labels, and an off connector has one status', async ({ page }) => {
  await page.goto('/settings/integrations')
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

test('the full-page user profile loads standalone with humanized attribute labels and linked accounts', async ({ page }) => {
  await page.goto('/people/u-uhura')
  const profile = page.locator('.person-page')
  await expect(profile.getByRole('heading', { level: 1, name: 'Nyota Uhura' })).toBeVisible()
  await profile.getByRole('tab', { name: /Attributes/ }).click()
  // EPIC #99: "jobLevel" reads as "Job level", with no raw attribute key ID shown.
  await expect(profile.getByText('Job level', { exact: true })).toBeVisible()
  await expect(profile.getByText('jobLevel', { exact: true })).toHaveCount(0)
  await profile.getByRole('tab', { name: /Accounts/ }).click()
  await expect(profile.getByText('Okta', { exact: true })).toBeVisible()
})
