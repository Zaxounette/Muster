import { expect, test } from '@playwright/test'
import { nav, product } from './helpers'

// The root cause page (design critique, Next 10, board 5).

test('a root cause row opens its page: what happened, the fix, the people', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  await page.goto('/ui/')
  await product(page, 'Baseline Watch')
  await nav(page, 'Findings')
  await page.getByRole('link', { name: 'Push failed' }).first().click()
  await expect(page).toHaveURL(/\/ui\/tests\/rc\/rc-[0-9a-f]+$/)

  await expect(page.getByRole('heading', { name: 'Push failed' })).toBeVisible()
  // M4: one H1 (the issue), one card: what happened (3 sentences at most), one fix list.
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
  await expect(page.getByRole('heading', { name: 'What happened', exact: true })).toBeVisible()
  const card = page.locator('.rcp-issue')
  await expect(card.locator('.rcp-summary')).toContainText('did not push this group')
  await expect(card.locator('.rcp-summary')).not.toContainText('healthy since')
  // The steps for this issue come from the plugin; the core adds the last step. One list, 5 at most.
  const fix = card.locator('.rcp-fix ol li')
  await expect(fix.first()).toContainText('Push Groups')
  await expect(fix.last()).toHaveText(/Select Retest now, or wait for the next sync/)
  expect(await fix.count()).toBeLessThanOrEqual(5)
  await expect(page.locator('.rcp-fix')).toHaveCount(1)
  // The step's own status line is evidence, on request.
  await expect(card.locator('details.rcp-evidence-box')).not.toHaveAttribute('open', /.*/)
  // A console link is a link only, to an https admin page, in a new tab.
  const consoleLink = page.getByRole('link', { name: /Open the applications in Okta/ })
  await expect(consoleLink).toHaveAttribute('href', /^https:\/\/.+\/admin\/apps\/active$/)
  await expect(consoleLink).toHaveAttribute('target', '_blank')

  // People: a row opens the grant drawer; the page stays.
  await page.locator('.rcp-person').first().click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // In-app Comments / Conversation are shelved (#192).
  await expect(page.getByRole('heading', { name: 'Activity' })).toHaveCount(0)

  // Back returns to the list.
  await page.goBack()
  await expect(page).toHaveURL(/\/ui\/tests$/)
  await expect(page.getByRole('link', { name: 'Push failed' }).first()).toBeVisible()
})

test('the breadcrumb returns to Tests', async ({ page, request }) => {
  const groups = (await (await request.get('/api/v1/finding-groups')).json()).groups as { id: string }[]
  await page.goto(`/ui/issues/rc/${groups[0].id}`)
  await expect(page.locator('.rcp-related')).toHaveCount(0)
  await page.getByRole('navigation', { name: 'Breadcrumb' }).getByRole('link', { name: 'Tests' }).click()
  await expect(page).toHaveURL(/\/ui\/tests$/)
})

test('a root cause carries its tickets and messages (S3)', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const groups = (await (await request.get('/api/v1/finding-groups')).json()).groups as { id: string; group: string; kind: string }[]
  const target = groups.find((g) => g.kind === 'systemic')!
  // Start clean: remove links that an earlier run left.
  const before = await (await request.get(`/api/v1/finding-groups/${target.id}`)).json()
  for (const link of before.links ?? []) await request.delete(`/api/v1/finding-groups/${target.id}/links/${link.id}`)

  await page.goto(`/ui/issues/rc/${target.id}`)
  await page.getByRole('button', { name: 'Add a link' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Address').fill('http://jira.example.com/browse/IT-42')
  await expect(dialog.getByRole('button', { name: 'Add the link' })).toBeDisabled()
  await dialog.getByLabel('Address').fill('https://jira.example.com/browse/IT-42')
  await dialog.getByLabel(/Label/).fill('IT-42')
  await dialog.getByRole('button', { name: 'Add the link' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  const link = page.getByRole('link', { name: /IT-42/ })
  await expect(link).toHaveAttribute('href', 'https://jira.example.com/browse/IT-42')
  await expect(link).toHaveAttribute('target', '_blank')
  await expect(link).toHaveAttribute('rel', 'noreferrer noopener')

  await page.getByRole('button', { name: 'Remove the link IT-42' }).click()
  await expect(page.getByRole('link', { name: /IT-42/ })).toHaveCount(0)
})
