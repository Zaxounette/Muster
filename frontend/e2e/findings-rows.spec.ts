import { expect, test } from '@playwright/test'

// Findings rows (design critique, Next 11, board 2) — EPIC #99 unified Tests table & PostureHero.

test('one toolbar: app with counts, PostureHero, and a search in the URL', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const body = await (await request.get('/api/v1/tests')).json()
  await page.goto('/tests')
  // The counts arrive with the list.
  await expect(page.locator('tbody tr').first()).toBeVisible()

  await page.locator('.toolbar').getByRole('button', { name: /^App\b/ }).click()
  const options = await page.getByRole('option').allInnerTexts()
  await page.keyboard.press('Escape')
  expect(options.length).toBeGreaterThan(0)
  expect(body.items.length).toBeGreaterThan(0)

  await page.getByRole('searchbox', { name: /Search tests/ }).fill('maya')
  await expect(page).toHaveURL(/q=maya/)
  const rows = page.locator('tbody tr')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('Push failed')

  // PostureHero and single filter bar (no legacy Load again button).
  await expect(page.getByRole('button', { name: 'Load again' })).toHaveCount(0)
  await expect(page.locator('.posture-hero')).toBeVisible()
})

test('rows have one menu, unified Status column, and clicking a failing root cause row opens its detail page', async ({
  page,
}) => {
  await page.goto('/tests')
  // Unified Status column replaces Severity; no Severity column.
  await expect(page.getByRole('columnheader', { name: 'Status' })).toHaveCount(1)
  await expect(page.getByRole('columnheader', { name: 'Severity' })).toHaveCount(0)

  const first = page.locator('tbody tr', { hasText: 'Push failed' }).first()
  await expect(first).toBeVisible()
  await first.getByRole('button', { name: /^Actions for / }).click()
  await expect(page.getByRole('menuitem', { name: 'Open details' })).toBeVisible()
  await page.keyboard.press('Escape')
  // A click on the row (not on a control) opens the root cause page.
  await first.locator('td').nth(1).click()
  await expect(page).toHaveURL(/\/tests\/rc\/\d{3}(-\d{3})?$/)
})

test('Kind and Status: single filter bar, sidebar Tests badge matches PostureHero Failing count', async ({
  page,
  request,
}) => {
  const testsBody = await (await request.get('/api/v1/tests')).json()
  const failing = testsBody.summary.failing
  await page.goto('/tests')
  // EPIC #99: Tests badge shows total open failing tests across access + leavers + risks.
  await expect(page.getByRole('link', { name: new RegExp(`^Tests\\s*${failing}$`) })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Status\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Kind\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^App\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Owner\b/ })).toBeVisible()
  await expect(page.locator('.rc-phase-head')).toHaveCount(0)

  // Filtering by Kind: Risk shows risk rows cleanly.
  await page.locator('.toolbar').getByRole('button', { name: /^Kind\b/ }).click()
  await page.getByRole('option', { name: 'Risk' }).click()
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(/kind=risk/)
  await expect(page.locator('tbody tr').first()).toBeVisible()
  await expect(page.locator('.rc-phase-head')).toHaveCount(0)
})

test('permanent 6-digit numeric Test IDs render on /tests, support search, and resolve /tests/rc/<id> (#102)', async ({
  page,
}) => {
  await page.goto('/tests')
  const firstBadge = page.locator('tbody tr .test-id').first()
  await expect(firstBadge).toBeVisible()
  const badgeText = (await firstBadge.innerText()).trim()
  expect(badgeText).toMatch(/^\d{3}(-\d{3})?$/)

  // Search by 6-digit padded form finds the exact test
  const padded = badgeText.replace('-', '').padStart(6, '0')
  await page.getByRole('searchbox', { name: 'Search tests' }).fill(padded)
  await expect(page.locator('tbody tr .test-id', { hasText: badgeText }).first()).toBeVisible()

  // Direct navigation to /tests/rc/<display_id> renders Test Detail with the same badge
  await page.goto(`/tests/rc/${badgeText}`)
  await expect(page.locator('.rcp-meta .test-id')).toHaveText(badgeText)
})
