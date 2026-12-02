import { expect, test } from '@playwright/test'

// Findings rows (design critique, Next 11, board 2).

test('one toolbar: app with counts, and a search in the URL', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const body = await (await request.get('/api/v1/tests')).json()
  await page.goto('/ui/baseline/findings')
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

  // Summary strip and single filter bar (no legacy Load again button).
  await expect(page.getByRole('button', { name: 'Load again' })).toHaveCount(0)
  await expect(page.locator('.summary-strip')).toBeVisible()
})

test('rows have one menu, and clicking a failing root cause row opens its detail page', async ({ page }) => {
  await page.goto('/ui/baseline/findings')
  const first = page.locator('tbody tr', { hasText: 'Push failed' }).first()
  await expect(first).toBeVisible()
  await first.getByRole('button', { name: /^Actions for / }).click()
  await expect(page.getByRole('menuitem', { name: 'Open details' })).toBeVisible()
  await page.keyboard.press('Escape')
  // A click on the row (not on a control) opens the root cause page.
  await first.locator('td').nth(1).click()
  await expect(page).toHaveURL(/\/tests\/rc\/rc-[0-9a-f]+$/)

  await page.goto('/ui/baseline/findings?view=findings')
  const row = page.locator('tbody tr').first()
  // No row of buttons: one menu per row.
  await expect(row.getByRole('button', { name: 'Acknowledge' })).toHaveCount(0)
  await row.getByRole('button', { name: /^Actions for the finding of / }).click()
  await expect(page.getByRole('menuitem', { name: 'Acknowledge' })).toBeVisible()
  await page.getByRole('menuitem', { name: 'Assign' }).click()
  await expect(page.getByRole('dialog', { name: /Assign/ })).toBeVisible()
  await page.keyboard.press('Escape')
  // Unified Status column (Passing / Failing) replaces Severity; no Severity column.
  await expect(page.getByRole('columnheader', { name: 'Status' })).toHaveCount(1)
  await expect(page.getByRole('columnheader', { name: 'Severity' })).toHaveCount(0)
})

test('Kind and Status: single filter bar, one badge, and the Overview opens the risks', async ({ page, request }) => {
  const overview = await (await request.get('/api/v1/overview')).json()
  const stuck = overview.needs_action.stuck
  await page.goto('/ui/baseline/findings')
  // The badge is the lifecycle issues past the SLA (M2), the Overview's number.
  await expect(page.getByRole('link', { name: new RegExp(`^Tests\\s*${stuck}$`) })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Status\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Kind\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^App\b/ })).toBeVisible()
  await expect(page.locator('.toolbar').getByRole('button', { name: /^Owner\b/ })).toBeVisible()
  await expect(page.locator('.rc-phase-head')).toHaveCount(0)

  await page.goto('/ui/baseline/overview')
  await page.getByRole('link', { name: 'Open the risks' }).click()
  await expect(page).toHaveURL(/issues=risks|kind=risk/)
  await expect(page.locator('tbody tr').first()).toBeVisible()
  await expect(page.locator('.rc-phase-head')).toHaveCount(0)
})
