// End-to-end tests in a real browser (plan §9: main flows in Arabic and English, before each release).
//   E2E_BASE_URL=https://securefin-depi.vercel.app npx playwright test      the live site (read-only by default)
//   npx playwright test                                                    http://localhost:5173 (dev_stack.py)
//   E2E_WRITE=1 ...                                                        also the tests that store data
// Locally it drives the installed Microsoft Edge (no browser download); CI sets E2E_CHANNEL=chromium after
// `npx playwright install chromium`.
import { defineConfig } from '@playwright/test'

const channel = process.env.E2E_CHANNEL ?? 'msedge'

export default defineConfig({
  testDir: './e2e',
  testMatch: /.*\.e2e\.ts$/,
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:5173',
    ...(channel === 'chromium' ? {} : { channel }),
    headless: true,
    locale: 'ar-EG',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
})
