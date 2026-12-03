import { expect, test } from '@playwright/test'

// EPIC #99: root URL routing, /ui/* 308 redirects, PostureHero pod filtering,
// sidebar navigation & theme switch, and Reports Chart|Table view switch.

test('root routing redirects / and /home to /tests, and /ui/* returns 308 preserving query strings', async ({
  page,
  request,
}) => {
  // Server-level 308 permanent redirect for /ui/* preserving query string.
  const redir = await request.get('/ui/tests?status=failing', { maxRedirects: 0 })
  expect(redir.status()).toBe(308)
  expect(redir.headers()['location']).toBe('/tests?status=failing')

  const uiRoot = await request.get('/ui', { maxRedirects: 0 })
  expect(uiRoot.status()).toBe(308)

  // Browser navigation to / and /home lands on /tests.
  await page.goto('/')
  await expect(page).toHaveURL(/\/tests$/)
  await expect(page.getByRole('heading', { name: 'Tests', level: 1 })).toBeVisible()

  await page.goto('/home')
  await expect(page).toHaveURL(/\/tests$/)

  // Browser navigation to /ui/tests?status=failing lands on /tests?status=failing.
  await page.goto('/ui/tests?status=failing')
  await expect(page).toHaveURL(/\/tests\?status=failing$/)

  // Primary nav is Tests | People | Access | Reports (no Home item).
  const nav = page.locator('aside.sidebar nav')
  await expect(nav.getByRole('link', { name: /^Tests\b/ })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'People' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Access' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Reports' })).toBeVisible()
  await expect(nav.getByRole('link', { name: /^Home\b/ })).toHaveCount(0)
})

test('PostureHero pod filtering works on /tests, /people, and /access', async ({ page, request }) => {
  await request.post('/api/v1/reconcile')

  // /tests PostureHero pod filtering
  await page.goto('/tests')
  const testsHero = page.getByRole('region', { name: 'Test summary' })
  await expect(testsHero).toBeVisible()
  const testsFailingPod = testsHero.getByRole('button', { name: /Failing/ })
  await testsFailingPod.click()
  await expect(testsFailingPod).toHaveAttribute('aria-pressed', 'true')
  await expect(testsHero.getByRole('button', { name: /Filtered to .*Clear/ })).toBeVisible()
  await testsHero.getByRole('button', { name: /Filtered to .*Clear/ }).click()
  await expect(testsFailingPod).toHaveAttribute('aria-pressed', 'false')

  // /people PostureHero pod filtering + zero math gap
  await page.goto('/people')
  const peopleHero = page.getByRole('region', { name: 'Users summary' })
  await expect(peopleHero).toBeVisible()
  const failingNum = Number(await peopleHero.locator('.posture-hero-num-bad').innerText())
  const pendingNum = Number(await peopleHero.locator('.posture-hero-num-warn').innerText())
  const passingNum = Number(await peopleHero.locator('.posture-hero-num-ok').innerText())
  const totalMatch = (await peopleHero.locator('.posture-hero-headline-sub').innerText()).match(/of (\d+) users passing/)
  expect(totalMatch).not.toBeNull()
  expect(failingNum + pendingNum + passingNum).toBe(Number(totalMatch![1]))

  const peopleFailingPod = peopleHero.getByRole('button', { name: /Failing/ })
  await peopleFailingPod.click()
  await expect(peopleFailingPod).toHaveAttribute('aria-pressed', 'true')
  await peopleHero.getByRole('button', { name: /Filtered to .*Clear/ }).click()
  await expect(peopleFailingPod).toHaveAttribute('aria-pressed', 'false')

  // /access PostureHero pod filtering + Clear filters reset
  await page.goto('/access')
  const accessHero = page.getByRole('region', { name: 'Access summary' })
  await expect(accessHero).toBeVisible()
  const accessFailingPod = accessHero.getByRole('button', { name: /Failing/ })
  await accessFailingPod.click()
  await expect(accessFailingPod).toHaveAttribute('aria-pressed', 'true')
  await expect(page).toHaveURL(/result=failing/)
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(accessFailingPod).toHaveAttribute('aria-pressed', 'false')
})

test('sidebar Light | Dark | Auto theme switch updates theme and persists', async ({ page }) => {
  await page.goto('/tests')
  const themeSwitch = page.locator('.sidebar-theme-seg')
  await expect(themeSwitch).toBeVisible()

  await themeSwitch.getByRole('radio', { name: 'Dark' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  expect(await page.evaluate(() => window.localStorage.getItem('muster_theme'))).toBe('dark')

  await themeSwitch.getByRole('radio', { name: 'Light' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  expect(await page.evaluate(() => window.localStorage.getItem('muster_theme'))).toBe('light')

  await themeSwitch.getByRole('radio', { name: 'Auto' }).click()
  expect(await page.evaluate(() => window.localStorage.getItem('muster_theme'))).toBe('system')
})

test('Reports Chart | Table segmented switch toggles views cleanly', async ({ page }) => {
  await page.goto('/reports')
  await expect(page.locator('.cov-bars')).toBeVisible()
  await page.getByRole('radio', { name: 'Table' }).click()
  await expect(page.locator('table.table')).toBeVisible()
  await expect(page.locator('.cov-bars')).toHaveCount(0)
  await page.getByRole('radio', { name: 'Chart' }).click()
  await expect(page.locator('.cov-bars')).toBeVisible()
})
