import { expect, test } from '@playwright/test'

// Grant drawer (design critique, Next 7, board 3).

test('the drawer says what is wrong, tags the root cause, and acts', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const grants = (await (await request.get('/api/v1/grants?result=problems&limit=50')).json()).grants as {
    id: string
    lifecycle: string
  }[]
  const target = grants.find((g) => g.lifecycle !== 'leaver')!
  const detail = await (await request.get(`/api/v1/grants/${encodeURIComponent(target.id)}`)).json()

  await page.goto(`/ui/baseline/grants?grant=${encodeURIComponent(target.id)}`)
  const drawer = page.getByRole('dialog')
  // The sentence comes first, before the chain.
  await expect(drawer.locator('.gd-sentence')).toHaveText(detail.summary)
  await expect(drawer.getByText('Root cause', { exact: true }).first()).toBeVisible()
  await expect(drawer.getByText('failed here')).toHaveCount(0)

  // Actions for this finding; a dialog opens and closes without a change.
  await drawer.getByRole('button', { name: 'Assign' }).click()
  await expect(page.getByRole('dialog', { name: /Assign/ })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: /Assign/ })).toHaveCount(0)

  // The footer opens the root cause by its URL.
  await drawer.getByRole('link', { name: 'Open the issue' }).click()
  await expect(page).toHaveURL(new RegExp(`/ui/tests/rc/${detail.finding.group_id}$`))
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a conformant grant has no action footer', async ({ page, request }) => {
  const grants = (await (await request.get('/api/v1/grants?result=conformant&limit=1')).json()).grants
  await page.goto(`/ui/baseline/grants?grant=${encodeURIComponent(grants[0].id)}`)
  const drawer = page.getByRole('dialog')
  await expect(drawer.locator('.gd-sentence')).toHaveText('The access arrived as the baseline says.')
  await expect(drawer.getByRole('link', { name: 'Open the issue' })).toHaveCount(0)
})
