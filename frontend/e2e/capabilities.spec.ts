import { expect, test } from '@playwright/test'

test('Core edition exposes Core Settings tabs and hides non-Core tabs', async ({ page }) => {
  await page.route('**/api/v1/capabilities', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        edition: 'core',
        features: {
          connectors: true,
          checks: true,
          baselines: true,
          api_tokens: true,
          local_admin: true,
        },
      }),
    })
  })

  await page.goto('/ui/home')
  await page.getByRole('button', { name: 'Settings' }).click()

  // Core Settings tabs stay visible.
  await expect(page.getByRole('tab', { name: 'Integrations' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Baselines' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'API tokens' })).toBeVisible()

  // Settings > Tests lives inside the Tests page.
  await expect(page.getByRole('tab', { name: 'Tests' })).toHaveCount(0)

  // Non-Core Settings tabs do not exist in Core.
  await expect(page.getByRole('tab', { name: 'Routing' })).toHaveCount(0)
  await expect(page.getByRole('tab', { name: 'SLAs' })).toHaveCount(0)
  await expect(page.getByRole('tab', { name: 'Users' })).toHaveCount(0)
})
