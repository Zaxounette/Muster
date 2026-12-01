import { expect, test } from '@playwright/test'

// Overview as triage (design critique, Next 6, board 1).

test('the overview leads with what needs action, and each row opens its root cause', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const overview = await (await request.get('/api/v1/overview')).json()
  await page.goto('/ui/baseline/overview')

  const triage = page.locator('section.triage')
  await expect(triage.getByText('Needs action')).toBeVisible()
  // Nothing comes before it except a vendor incident banner.
  const first = page.locator('[role="tabpanel"]:visible > *').first()
  // M8: Home shows the setup steps first while a necessary step is open.
  await expect(first).toHaveClass(/triage|incident-banner|setup/)

  if (overview.needs_action.stuck === 0) {
    await expect(triage.getByRole('heading', { name: /No issue is past the/ })).toBeVisible()
    return
  }
  await expect(triage.getByRole('heading', { name: /past the \d+ min SLA/ })).toBeVisible()
  const top = overview.needs_action.top[0]
  const link = triage.locator(`a[href$="/rc/${top.id}"]`)
  await expect(link).toBeVisible()
  await link.click()
  await expect(page).toHaveURL(new RegExp(`/ui/tests/rc/${top.id}$`))
  await expect(page.getByRole('heading', { name: 'What happened', exact: true })).toBeVisible()
})

test('the overview has one home per concept', async ({ page }) => {
  await page.goto('/ui/baseline/overview')
  await expect(page.getByRole('heading', { name: 'Chain health' })).toBeVisible()
  // M10: the cadence is in the last-tested tooltip; the mix and the gaps live on Proof strength.
  await expect(page.locator('.page-actions .page-sync-time')).toHaveAttribute('title', /Last full sync|No full sync yet/)
  for (const gone of ['Cadence', 'Verification mix', 'SLA backstop']) {
    await expect(page.getByRole('heading', { name: gone, exact: true })).toHaveCount(0)
  }
  // Vendor status is one line until the viewer opens it.
  const toggle = page.getByRole('button', { name: 'Show vendor status' })
  if (await toggle.count()) {
    await toggle.click()
    await expect(page.getByRole('button', { name: 'Hide vendor status' })).toHaveAttribute('aria-expanded', 'true')
  }
  // Cards are links to the page that owns the number.
  await page.getByRole('link', { name: /Proven at the app/ }).click()
  await expect(page).toHaveURL(/\/ui\/reports$/)
})

test('the leavers line opens the leaver issues', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const line = (await (await request.get('/api/v1/overview')).json()).leavers
  test.skip(!line || line.open === 0, 'no open leaver root cause in this tenant')
  await page.goto('/ui/baseline/overview')
  await page.getByRole('link', { name: 'Open the leaver issues' }).click()
  await expect(page).toHaveURL(/\/ui\/tests\?lifecycle=leavers$/)
})

test('Core Settings shows Integrations, Baselines, and API tokens only', async ({ page }) => {
  await page.goto('/ui/home')
  await page.getByRole('button', { name: 'Settings' }).click()
  await expect(page.getByRole('tab', { name: 'Integrations' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Baselines' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'API tokens' })).toBeVisible()
  await expect(page.getByRole('tab', { name: /^Users/ })).toHaveCount(0)
})
