import { expect, test } from '@playwright/test'

// Structured baselines editor (dedicated full-width view at /settings/baselines/:id and /new, EPIC #99).

test('baselines open as a table, and an edit opens the dedicated full-width editor with live preview', async ({
  page,
}) => {
  await page.goto('/settings/baselines')
  const table = page.getByRole('table', { name: 'Baselines' })
  await expect(table.getByText('department is Support')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Spec YAML' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Edit support-l1' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines\/support-l1$/)
  await expect(page.getByRole('heading', { level: 1, name: 'Edit support-l1' })).toBeVisible()
  await expect(page.getByRole('button', { name: '← Baselines' })).toBeVisible()

  const aside = page.locator('.bl-sticky-panel')
  await expect(aside).toContainText(/\d+ users match now · no change|1 user matches now · no change/)
  // Suggestions are the values the IdP sends.
  await page.locator('#bl-cond-val-1').click()
  await expect(aside.getByRole('button', { name: 'L2' })).toBeVisible()
  await aside.getByRole('button', { name: 'L2' }).click()
  await expect(page.locator('#bl-cond-val-1')).toHaveValue('L2')
  await expect(aside).toContainText(/match(es)? now/)

  await aside.getByRole('button', { name: 'Preview changes' }).click()
  await expect(aside.locator('.bl-publish-box')).toBeVisible()
  await expect(aside.getByLabel(/Reason/)).toBeVisible()
  // Removing access needs a reason before publish.
  await expect(aside.getByRole('button', { name: /^Publish version/ })).toBeDisabled()

  // Breadcrumb returns to the Baselines list and drops the draft.
  await page.getByRole('button', { name: '← Baselines' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines$/)
  await expect(page.getByRole('table', { name: 'Baselines' })).toBeVisible()
})

test('Edit as YAML is the second view, in the URL', async ({ page }) => {
  await page.goto('/settings/baselines')
  await page.getByRole('button', { name: 'Edit as YAML' }).click()
  await expect(page).toHaveURL(/mode=yaml/)
  await expect(page.getByRole('textbox', { name: 'Spec YAML' })).toBeVisible()
  await page.getByRole('button', { name: 'Structured view' }).click()
  await expect(page.getByRole('table', { name: 'Baselines' })).toBeVisible()
})

test('a new baseline opens at /settings/baselines/new and needs a name, condition, and access', async ({ page }) => {
  await page.goto('/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines\/new$/)
  const preview = page.locator('.bl-sticky-panel').getByRole('button', { name: 'Preview changes' })
  await expect(preview).toBeDisabled()
  await page.getByLabel('Name', { exact: true }).fill('finance')
  await expect(page.getByText('A baseline named finance exists.')).toBeVisible()
})

test('#61: the attribute is chosen from the profile schema, with search; other text is not kept', async ({ page }) => {
  await page.goto('/settings/baselines/new')
  await expect(page.getByText(/Attributes from the .+ profile schema, read /)).toBeVisible()

  const attribute = page.getByRole('combobox', { name: 'Attribute 1' })
  await attribute.fill('depart')
  await expect(page.getByRole('option', { name: 'department' })).toBeVisible()
  await page.getByRole('option', { name: 'department' }).click()
  await expect(attribute).toHaveValue('department')

  // A custom attribute that no one has a value for yet is in the list too.
  await attribute.fill('costcenter')
  await expect(page.getByRole('option', { name: 'costCenterCode' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(attribute).toHaveValue('department')

  // Text that is not an attribute finds nothing and is not kept.
  await attribute.fill('favouriteColour')
  await expect(page.getByText('No matching attributes.')).toBeVisible()
  await page.keyboard.press('Tab')
  await expect(attribute).not.toHaveValue('favouriteColour')

  // Refresh reads the schema again.
  await page.getByRole('button', { name: 'Refresh attributes' }).click()
  await expect(page.getByText('The attribute list is up to date.').first()).toBeVisible()
})
