import { expect, test } from '@playwright/test'

// Visual system (design critique, Next 9): one Select, tokens.

test('form selects are the UI SDK Select, named, and they work', async ({ page }) => {
  await page.goto('/ui/settings/api-tokens')
  await page.getByRole('button', { name: 'Create a token' }).click()
  const expires = page.getByRole('combobox', { name: /Expires in/ })
  await expect(expires).toBeVisible()
  await expect(page.locator('select')).toHaveCount(0)

  await expires.click()
  await page.getByRole('option', { name: '180 days' }).click()
  await expect(expires).toContainText('180 days')
})

test('text uses the six sizes, and KPI labels are sentence case', async ({ page }) => {
  await page.goto('/ui/baseline/overview')
  await expect(page.locator('.kpi-label').first()).toBeVisible()
  const sizes = await page.evaluate(() => {
    const seen = new Set<string>()
    for (const el of document.querySelectorAll('body *')) {
      const node = el as HTMLElement
      if (!node.offsetParent || !node.childNodes.length) continue
      const hasText = [...node.childNodes].some((c) => c.nodeType === 3 && c.textContent?.trim())
      if (hasText && !node.closest('svg')) seen.add(getComputedStyle(node).fontSize)
    }
    return [...seen]
  })
  for (const size of sizes) expect(['11px', '12px', '14px', '16px', '20px', '28px']).toContain(size)
  await expect(page.locator('.kpi-label').first()).toHaveCSS('text-transform', 'none')
})

test('at 1024 px the sidebar is a 64 px icon rail, and the page starts at the top', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 })
  await page.goto('/ui/baseline/findings')
  const rail = await page.locator('.sidebar').boundingBox()
  expect(Math.round(rail!.width)).toBe(64)
  // Labels are hidden but stay the accessible names, with a tooltip.
  const findings = page.getByRole('link', { name: /^Tests/ })
  await expect(findings).toBeVisible()
  await expect(findings).toHaveAttribute('title', 'Tests')
  const head = await page.locator('.page-head').boundingBox()
  expect(head!.y).toBeLessThan(40)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})
