import { expect, test } from '@playwright/test'

test('the Users page shows local accounts without SSO or custom roles', async ({ page }) => {
  await page.goto('/ui/settings/users')
  await expect(page.getByRole('heading', { name: 'Local accounts' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add a user' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Add a role' })).toHaveCount(0)
  await expect(page).toHaveTitle('Users · Muster')
})
