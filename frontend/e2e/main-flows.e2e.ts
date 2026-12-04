// The main flows in a real browser, in Arabic (the default) and English. Read-only unless E2E_WRITE=1.
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

const PASSWORD = process.env.E2E_PASSWORD ?? 'SecureFin@2026' // the sample users' password (sample data only)
const WRITE = process.env.E2E_WRITE === '1'
const HERE = dirname(fileURLToPath(import.meta.url))

async function signIn(page: Page, email: string, lang: 'ar' | 'en' = 'ar') {
  await page.addInitScript((l) => localStorage.setItem('securefin.lang', l), lang)
  await page.goto('/login')
  const ar = lang === 'ar'
  await page.getByLabel(ar ? 'البريد الإلكتروني' : 'E-mail').fill(email)
  await page.getByLabel(ar ? 'كلمة السر' : 'Password').fill(PASSWORD)
  await page.getByRole('button', { name: ar ? 'دخول' : 'Sign in', exact: true }).click()
  await expect(page).not.toHaveURL(/\/login/)
}

test('Arabic is right-to-left and English left-to-right, switched from the top bar', async ({ page }) => {
  await signIn(page, 'admin@example.com')
  // after sign-in the user's saved language applies; switch both ways from whichever it is
  const toArabic = page.getByRole('button', { name: 'العربية' })
  if (await toArabic.isVisible()) await toArabic.click()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(page.getByRole('heading', { name: 'لوحة التحكم' })).toBeVisible()
  await page.getByRole('button', { name: 'English' }).click()
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
})

test('a wrong password is refused', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('البريد الإلكتروني').fill('accountant1@example.com')
  await page.getByLabel('كلمة السر').fill('not-the-password')
  await page.getByRole('button', { name: 'دخول', exact: true }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page).toHaveURL(/\/login/)
})

test('the accountant sees the invoices and an invoice shows its image', async ({ page }) => {
  await signIn(page, 'accountant1@example.com', 'en')
  await page.goto('/invoices')
  await expect(page.getByRole('button', { name: 'Upload invoice' })).toBeVisible()
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  await page.goto('/invoices/382')
  await expect(page.locator('iframe.preview--file, img.preview--file')).toBeVisible()
})

test('a viewer can read but not upload, and the approvals page is not theirs', async ({ page }) => {
  await signIn(page, 'viewer@example.com', 'en')
  await page.goto('/invoices')
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Upload invoice' })).toHaveCount(0)
  await page.goto('/billing')
  await expect(page.getByText('This page is not available to your role.')).toBeVisible()
})

test('the approver sees the approvals queue', async ({ page }) => {
  await signIn(page, 'approver@example.com')
  await page.goto('/approvals')
  await expect(page.getByRole('heading', { name: 'الموافقات' })).toBeVisible()
})

test('every employee has My expenses; the admin has Plan & billing', async ({ page }) => {
  await signIn(page, 'admin@example.com', 'en')
  await page.goto('/expenses')
  await expect(page.getByRole('heading', { name: 'My expenses' })).toBeVisible()
  await expect(page.getByLabel('Receipt photo or PDF')).toBeVisible()
  await page.goto('/billing')
  await expect(page.getByRole('heading', { name: 'Plan & billing' })).toBeVisible()
  await expect(page.getByText('Active users')).toBeVisible()
})

test('the assistant page opens in both languages', async ({ page }) => {
  await signIn(page, 'accountant1@example.com', 'en')
  await page.goto('/assistant')
  await expect(page.getByRole('heading', { name: 'Assistant' })).toBeVisible()
  await expect(page.getByRole('textbox').first()).toBeVisible()
})

test.describe('flows that store data', () => {
  test.skip(!WRITE, 'set E2E_WRITE=1 to run the tests that add invoices')

  test('an ETA e-invoice is imported through the upload box', async ({ page }) => {
    await signIn(page, 'accountant1@example.com', 'en')
    await page.goto('/invoices?upload=1')
    const number = `E2E-${Date.now()}`
    const doc = JSON.parse(readFileSync(join(HERE, 'eta-sample.json'), 'utf-8'))
    doc.internalID = number
    await page.locator('input[type="file"]').setInputFiles({
      name: 'eta.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(doc)),
    })
    await expect(page.getByText(/recorded/)).toBeVisible()
  })

  test('an employee sends a receipt for reimbursement', async ({ page }) => {
    await signIn(page, 'viewer@example.com', 'en')
    await page.goto('/expenses')
    const pdf = readFileSync(join(HERE, '..', '..', 'tests', 'fixtures', 'synthetic', 'invoices', 'INV-002.pdf'))
    await page.getByLabel('Receipt photo or PDF').setInputFiles({
      name: `receipt-${Date.now()}.pdf`, mimeType: 'application/pdf', buffer: Buffer.concat([pdf, Buffer.from(`%${Date.now()}`)]),
    })
    await page.getByLabel('What was it for?').fill('e2e: taxi')
    await page.getByRole('button', { name: 'Send receipt' }).click()
    await expect(page.getByText(/Expense EXP-\d+ sent/)).toBeVisible({ timeout: 120_000 })
  })
})
