import { expect, test } from '@playwright/test'

// Structured baselines editor (design critique, Later 12, board 8).

test('baselines open as a table, and an edit previews through the same flow', async ({ page }) => {
  await page.goto('/ui/settings/baselines')
  const table = page.getByRole('table', { name: 'Baselines' })
  await expect(table.getByText('department is Support')).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Spec YAML' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Edit support-l1' }).click()
  const effect = page.locator('.bl-effect')
  await expect(effect).toContainText(/\d+ people match now · no change|1 person matches now · no change/)
  // Suggestions are the values the IdP sends.
  await page.getByRole('textbox', { name: 'Value 2' }).click()
  await expect(effect.getByRole('button', { name: 'L2' })).toBeVisible()
  await effect.getByRole('button', { name: 'L2' }).click()
  await expect(page.getByRole('textbox', { name: 'Value 2' })).toHaveValue('L2')
  await expect(effect).toContainText(/match(es)? now/)

  await effect.getByRole('button', { name: 'Preview the change' }).click()
  await expect(page.getByText('Preview of the change to support-l1.')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Publish' })).toBeVisible()
  // Removing access needs a reason before publish.
  await expect(page.getByRole('button', { name: /^Publish version/ })).toBeDisabled()

  // Cancel drops the draft.
  await effect.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('heading', { name: 'Publish' })).toHaveCount(0)
})

test('Edit as YAML is the second view, in the URL', async ({ page }) => {
  await page.goto('/ui/settings/baselines')
  await page.getByRole('button', { name: 'Edit as YAML' }).click()
  await expect(page).toHaveURL(/mode=yaml/)
  await expect(page.getByRole('textbox', { name: 'Spec YAML' })).toBeVisible()
  await page.getByRole('button', { name: 'Structured view' }).click()
  await expect(page.getByRole('table', { name: 'Baselines' })).toBeVisible()
})

test('a new baseline needs a name, a condition and access', async ({ page }) => {
  await page.goto('/ui/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  const preview = page.locator('.bl-effect').getByRole('button', { name: 'Preview the change' })
  await expect(preview).toBeDisabled()
  await page.locator('.bl-editor').getByPlaceholder('support-l1').fill('finance')
  await expect(page.getByText('A baseline named finance exists.')).toBeVisible()
})

test('#61: the attribute is chosen from the profile schema, with search; other text is not kept', async ({ page }) => {
  await page.goto('/ui/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  const editor = page.locator('.bl-editor')
  await expect(editor.locator('.bl-attr-status')).toContainText(/Attributes from the .+ profile schema, read /)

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
  await editor.getByRole('button', { name: 'Refresh attributes' }).click()
  await expect(page.getByText('The attribute list is up to date.').first()).toBeVisible()
})
