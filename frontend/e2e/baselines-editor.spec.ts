import { expect, test } from '@playwright/test'

// Proposal C: Guided Starter (/settings/baselines/new) & Single-Column Sentence Flow Editor (/settings/baselines/:id).

test('baselines open as a table, and an edit opens the single-column editor with Value Combobox and Preview card', async ({
  page,
}) => {
  await page.goto('/settings/baselines')
  const table = page.getByRole('table', { name: 'Baselines' })
  await expect(table.getByRole('columnheader', { name: 'Gets' })).toBeVisible()
  await expect(table.getByText('department is Support')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Discover baselines' })).toHaveCount(0)
  await expect(page.getByRole('textbox', { name: 'Spec YAML' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Edit support-l1' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines\/support-l1$/)
  await expect(page.getByRole('textbox', { name: 'Baseline ID' })).toHaveValue('support-l1')
  await expect(page.getByRole('button', { name: '← Baselines' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Who matches' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Expected access' })).toBeVisible()

  // Integrated Value Combobox lists discovered IdP values without a sticky sidebar.
  const valInput = page.locator('#bl-cond-val-1')
  await valInput.click()
  await expect(page.getByRole('option', { name: 'L2' })).toBeVisible()
  await page.getByRole('option', { name: 'L2' }).click()
  await expect(valInput).toHaveValue('L2')

  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  const previewCard = page.getByRole('region', { name: 'Preview' })
  await expect(previewCard).toBeVisible()
  await expect(previewCard.getByRole('columnheader', { name: 'Next Sync' })).toBeVisible()
  await expect(previewCard.getByText(/\d+ users? impacted/).first()).toBeVisible()

  // Expand matched users inside Preview.
  await previewCard.getByRole('button', { name: 'View users' }).click()
  await expect(previewCard.getByRole('button', { name: 'Hide users' })).toBeVisible()

  // Removing access requires a 5+ character reason with "Reason (Required)" placeholder and "Save" CTA.
  const reasonInput = previewCard.getByPlaceholder('Reason (Required)')
  await expect(reasonInput).toBeVisible()
  await expect(previewCard.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()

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

test('a new baseline opens Stage 1 Starter at /settings/baselines/new and validates duplicate IDs in Stage 2', async ({
  page,
}) => {
  await page.goto('/settings/baselines')
  await page.getByRole('button', { name: 'New baseline' }).click()
  await expect(page).toHaveURL(/\/settings\/baselines\/new$/)
  await expect(page.getByRole('heading', { level: 1, name: 'New baseline' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Or start from a pattern' })).toBeVisible()

  await page.getByRole('button', { name: '+ Start from scratch' }).click()
  await expect(page.getByRole('button', { name: '← Choose another starter' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Preview', exact: true })).toBeDisabled()

  await page.getByRole('textbox', { name: 'Baseline ID' }).fill('finance')
  await expect(page.getByText('A baseline named "finance" already exists.')).toBeVisible()
})

test('#61: the attribute is chosen from the profile schema, with search; other text is not kept', async ({ page }) => {
  await page.goto('/settings/baselines/new')
  await page.getByRole('button', { name: '+ Start from scratch' }).click()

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
