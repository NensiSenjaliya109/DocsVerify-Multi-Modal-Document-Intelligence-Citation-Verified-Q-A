import { expect, test } from '@playwright/test'

test.describe('DocuVerify E2E Navigation & Workflows', () => {
  test('renders Document Library, Citation Q&A, and Monitoring views', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByText('DocuVerify')).toBeVisible()
    await expect(page.getByText('Document Library')).toBeVisible()

    // Switch to Citation Q&A split-screen workspace
    await page.getByRole('button', { name: /Citation Q&A/i }).click()
    await expect(page.getByText('Citation-Verified Q&A')).toBeVisible()
    await expect(page.getByText('No PDF Selected')).toBeVisible()
    await expect(page.getByPlaceholder(/Ask a factual/i)).toBeVisible()

    // Switch to Monitoring dashboard
    await page.getByRole('button', { name: /Monitoring/i }).click()
    await expect(
      page.getByText(/System Monitoring|Could not load monitoring overview/i)
    ).toBeVisible()
  })

  test('displays sample Q&A prompt chips', async ({ page }) => {
    await page.goto('/')
    await page.getByRole('button', { name: /Citation Q&A/i }).click()
    await expect(page.getByRole('button', { name: /revenue for 2024/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /supply chain risks/i })).toBeVisible()
  })
})
