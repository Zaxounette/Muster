import { expect, test } from '@playwright/test'

// Grant drawer (design critique, Next 7, board 3) + EPIC #99 polish.

test('the drawer says what is wrong, tags the root cause, closes with ×, and opens the issue', async ({
  page,
  request,
}) => {
  await request.post('/api/v1/reconcile')
  const grants = (await (await request.get('/api/v1/grants?result=problems&limit=50')).json()).grants as {
    id: string
    lifecycle: string
  }[]
  const target = grants.find((g) => g.lifecycle !== 'leaver')!
  const detail = await (await request.get(`/api/v1/grants/${encodeURIComponent(target.id)}`)).json()

  await page.goto(`/access?grant=${encodeURIComponent(target.id)}`)
  const drawer = page.getByRole('dialog')
  // The sentence comes first, before the chain.
  await expect(drawer.locator('.gd-sentence')).toHaveText(detail.summary)
  await expect(drawer.getByText('Root cause', { exact: true }).first()).toBeVisible()
  await expect(drawer.getByText('failed here')).toHaveCount(0)

  // Raw response disclosure ("Show the response from Okta") expands cleanly when present.
  const rawBtn = drawer.getByRole('button', { name: /Show the response from/ }).first()
  if ((await rawBtn.count()) > 0) {
    await rawBtn.click()
    await expect(rawBtn).toHaveAttribute('aria-expanded', 'true')
  }

  // Actions for this finding; a dialog opens and closes without a change.
  await drawer.getByRole('button', { name: 'Assign' }).click()
  await expect(page.getByRole('dialog', { name: /Assign/ })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: /Assign/ })).toHaveCount(0)

  // EPIC #99: × close button closes the GrantDrawer cleanly.
  await drawer.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // Reopen and verify the footer opens the root cause by its root URL.
  await page.goto(`/access?grant=${encodeURIComponent(target.id)}`)
  await expect(drawer).toBeVisible()
  await drawer.getByRole('link', { name: 'Open the issue' }).click()
  await expect(page).toHaveURL(new RegExp(`/tests/rc/${detail.finding.group_id}$`))
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a conformant grant has no action footer and no false Root cause badge', async ({ page, request }) => {
  const grants = (await (await request.get('/api/v1/grants?result=conformant&limit=1')).json()).grants
  await page.goto(`/access?grant=${encodeURIComponent(grants[0].id)}`)
  const drawer = page.getByRole('dialog')
  await expect(drawer.locator('.gd-sentence')).toHaveText('The access arrived as the baseline says.')
  await expect(drawer.getByRole('link', { name: 'Open the issue' })).toHaveCount(0)
  await expect(drawer.getByText('Root cause', { exact: true })).toHaveCount(0)
})
