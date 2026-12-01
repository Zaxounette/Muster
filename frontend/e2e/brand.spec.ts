import { expect, test } from '@playwright/test'

// Logo and name (design critique open question 3: mark A, "chain check").

test('the mark follows the product, and the tab title names the page and product', async ({ page, request }) => {
  await page.goto('/ui/baseline/findings')
  const mark = page.locator('.sidebar .brand-mark')
  await expect(mark).toBeVisible()
  // Baseline Watch: a check in the final node.
  await expect(mark.locator('.brand-mark-glyph')).toHaveAttribute('d', /^M30\.5 21\.2/)
  await expect(page.locator('.brand-text .brand-title')).toHaveText('Muster')
  // M13: one word, no receding second word.
  await expect(page.locator('.wordmark-rest')).toHaveCount(0)
  await expect(page).toHaveTitle('Tests · Muster')

  // M12: one product, one mark, on every page (the leavers view too).
  await page.goto('/ui/tests?lifecycle=leavers')
  await expect(mark.locator('.brand-mark-glyph')).toHaveAttribute('d', /^M30\.5 21\.2/)

  // The favicon is the product's own mark, not a tool's default logo.
  const favicon = await (await request.get('/ui/favicon.svg')).text()
  expect(favicon).toContain('<title>Muster</title>')
  expect(favicon).not.toContain('863bff')
})
