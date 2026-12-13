import { expect, test } from '@playwright/test'
import { nav, product } from './helpers'

// Deep links, Back and refresh (design critique, Next 5) — root URLs (EPIC #99).

test('each page has a URL; refresh keeps it; Back returns', async ({ page }) => {
  await page.goto('/')
  await product(page, 'Baseline Watch')
  await nav(page, 'Grants')
  await expect(page).toHaveURL(/\/access$/)
  await nav(page, 'Findings')
  await expect(page).toHaveURL(/\/tests$/)

  await page.reload()
  await expect(page.getByRole('heading', { name: 'Tests' }).first()).toBeVisible()

  await page.goBack()
  await expect(page).toHaveURL(/\/access$/)
  await expect(page.getByRole('heading', { name: 'Access' }).first()).toBeVisible()

  await page.goto('/people?show=left')
  await expect(page).toHaveURL(/\/people\?show=left$/)
})

test('a root cause link opens that root cause', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')
  const groups = (await (await request.get('/api/v1/finding-groups')).json()).groups as { id: string }[]
  const target = groups[groups.length - 1].id
  await page.goto(`/tests/rc/${target}`)
  await expect(page.locator('.results-attn-head')).toBeVisible()

  // A root cause that does not exist (or closed) says so.
  await page.goto('/tests/rc/rc-does-not-exist')
  await expect(page.getByText(/This test issue is closed, or it does not exist\./)).toBeVisible()
})

test('the grant drawer has a URL, and Back closes it', async ({ page, request }) => {
  const grant = (await (await request.get('/api/v1/grants?limit=1')).json()).grants[0]
  await page.goto('/access')
  await page.goto(`/access?grant=${encodeURIComponent(grant.id)}`)
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByText(grant.person.name).first()).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(/\/access$/)
  await expect(drawer).toHaveCount(0)
})

test('filters and the person pane are in the URL, and legacy URLs normalize to root', async ({ page }) => {
  await page.goto('/ui/baseline/grants?result=all')
  await expect(page).toHaveURL(/\/access/)
  await expect(page.getByRole('button', { name: /^Status/ })).toBeVisible()

  await page.goto('/people/u-geordi')
  await expect(page.locator('.person-page').getByText('geordi.laforge@acme.test')).toBeVisible()
  // No names or emails in URLs: the person is an id.
  expect(page.url()).not.toContain('@')

  await page.goto('/ui/settings/connectors')
  await expect(page).toHaveURL(/\/integrations$/)
  await expect(page.getByRole('heading', { name: 'Integrations' }).first()).toBeVisible()
  await page.goto('/settings/slas')
  await expect(page).toHaveURL(/\/settings\/grace-periods$/)
  await expect(page.getByRole('heading', { name: 'Grace Period Settings' }).first()).toBeVisible()
  await nav(page, 'Baselines')
  await expect(page).toHaveURL(/\/settings\/baselines$/)
})
