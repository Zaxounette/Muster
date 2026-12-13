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

  await page.goto('/tests')
  await page.getByRole('button', { name: 'Settings' }).click()

  // Core Settings links stay visible (Integrations is a primary nav pillar).
  await expect(page.getByRole('link', { name: 'Grace Period Settings' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Baselines' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'API tokens' })).toBeVisible()

  // Settings > Tests lives inside the Tests page.
  await expect(page.getByRole('link', { name: 'Tests' })).toHaveCount(0)

  // Non-Core Settings links do not exist in Core.
  await expect(page.getByRole('link', { name: 'Routing' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'SLAs' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Users' })).toHaveCount(0)
})
