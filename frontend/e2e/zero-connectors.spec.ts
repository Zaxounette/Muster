import { expect, test } from '@playwright/test'
import { expectEnglishTimes } from './helpers'

// A fresh install: zero connectors is the default state, not an error. The
// Overview shows the setup checklist (design critique, Later 13, board 9).
test('a fresh install shows the setup steps, and leads to Connectors', async ({ page }) => {
  await page.goto('/ui/')
  await expect(page.getByText('0 of 3 required steps done · 0 of 1 optional')).toBeVisible()
  await expect(page.getByRole('heading', { name: /Connect at least one identity provider/ })).toBeVisible()
  // The choices come from the plugins, not the core.
  await expect(page.getByRole('button', { name: 'Connect Okta' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'After step 2' })).toBeDisabled()
  await expectEnglishTimes(page)

  // Run reconcile is off, and says why. The API refuses with the same hint.
  const run = page.getByRole('button', { name: 'Retest all' })
  await expect(run).toBeDisabled()
  await expect(page.locator('#reconcile-reason')).toHaveText('Connect the identity provider first.')
  const pass = await page.request.post('/api/v1/reconcile')
  expect(pass.status()).toBe(409)
  expect(await pass.text()).toContain('Settings > Integrations')

  // M8: Home shows the setup steps, and its nav item the progress, while a necessary step is open.
  await expect(page.getByRole('link', { name: /^Home\s*\d of 4/ })).toBeVisible()

  await page.getByRole('button', { name: 'Connect Okta' }).click()
  await expect(page.getByRole('heading', { name: 'Integrations' }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Available', exact: true })).toBeVisible()
})

test('empty lists say the cause, and the baselines can be confirmed', async ({ page }) => {
  await page.goto('/ui/baseline/findings')
  await expect(page.getByText('Nothing to show yet: no integration is set up.')).toBeVisible()
  await page.getByRole('button', { name: 'Open the setup steps' }).click()
  await expect(page).toHaveURL(/\/ui\/setup$/)

  const before = await (await page.request.get('/api/v1/setup')).json()
  const reqDoneBefore = before.steps.filter((s: { necessary: boolean; done: boolean }) => s.necessary && s.done).length
  await page.getByRole('button', { name: 'Mark as reviewed' }).click()
  await expect(page.getByText(`${reqDoneBefore + 1} of 3 required steps done`)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Mark as reviewed' })).toHaveCount(0)
})
