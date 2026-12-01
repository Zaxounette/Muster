import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

test('Settings > API tokens creates, rotates, and revokes tenant-wide tokens with 0 axe violations', async ({
  page,
}) => {
  for (const width of [1440, 1024]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/ui/settings/api-tokens')
    await expect(page.getByRole('heading', { name: 'API tokens', exact: true })).toBeVisible()
    await page.waitForTimeout(300)
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze()
    expect(result.violations, `axe at ${width}px`).toEqual([])
  }

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.getByRole('button', { name: 'Create a token' }).click()
  await page.getByPlaceholder('SIEM export').fill('CI export')
  await page.getByRole('button', { name: 'Create token' }).click()

  await expect(page.getByText('Copy this token now. You cannot see it again.')).toBeVisible()
  await expect(page.locator('.token-secret')).toContainText('muster_tok_')
  await page.getByRole('button', { name: 'Done' }).click()

  const row = page.locator('tr', { hasText: 'CI export' })
  await expect(row).toBeVisible()

  await row.getByRole('button', { name: 'Rotate' }).click()
  await page.getByRole('button', { name: 'Rotate token' }).click()
  await expect(page.getByText('Copy this token now. You cannot see it again.')).toBeVisible()
  await page.getByRole('button', { name: 'Done' }).click()

  await row.getByRole('button', { name: 'Revoke' }).click()
  await page.getByRole('button', { name: 'Revoke token' }).click()
  await expect(row.getByText('Revoked')).toBeVisible()
})
