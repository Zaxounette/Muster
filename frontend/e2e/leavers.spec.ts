import { expect, test } from '@playwright/test'
import { expectEnglishTimes, nav, product } from './helpers'

test('a leaver: access that remains, consolidated into People filters', async ({ page }) => {
  await page.goto('/people?show=left')

  const marco = page.locator('.person-tr', { hasText: 'William Riker' })
  await expect(marco).toBeVisible()
  await expect(marco.getByText('Offboarding', { exact: true })).toBeVisible()
  await expect(marco.getByText('Failing', { exact: true })).toBeVisible()
  await expectEnglishTimes(page)
})

test('retained access: a baseline account, and an account no baseline covers', async ({ page }) => {
  await page.goto('/')
  await product(page, 'Leavers Watch')
  await nav(page, 'Retained access')
  await expect(page.getByRole('link', { name: 'Access not removed' }).first()).toBeVisible()
  await expect(page.getByRole('link', { name: 'Account not removed' }).first()).toBeVisible()
})
