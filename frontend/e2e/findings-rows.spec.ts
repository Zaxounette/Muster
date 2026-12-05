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
  // Unified Status column.
  await expect(page.getByRole('columnheader', { name: 'Status' })).toHaveCount(1)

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

test('permanent 6-digit numeric Test IDs work via canonical URLs and search without UI pills (#102)', async ({
  page,
}) => {
  await page.goto('/tests')
  await expect(page.locator('.test-id')).toHaveCount(0)
  const firstLink = page.locator('tbody tr a.row-title').first()
  await expect(firstLink).toBeVisible()
  const href = (await firstLink.getAttribute('href')) || ''
  const match = href.match(/\/tests\/rc\/(\d{3}(?:-\d{3})?)$/)
  expect(match).not.toBeNull()
  const displayId = match![1]
  const titleText = (await firstLink.innerText()).trim()

  // Search by 6-digit padded form finds the exact test
  const padded = displayId.replace('-', '').padStart(6, '0')
  await page.getByRole('searchbox', { name: 'Search tests' }).fill(padded)
  await expect(page.locator('tbody tr a.row-title', { hasText: titleText }).first()).toBeVisible()

  // Direct navigation to /tests/rc/<display_id> renders Test Detail cleanly without a pill
  await page.goto(`/tests/rc/${displayId}`)
  await expect(page.locator('.rcp-meta .test-id')).toHaveCount(0)
  await expect(page.locator('h1.rcp-title')).toBeVisible()
})
