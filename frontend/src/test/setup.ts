import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

// Newer Node versions define their own empty localStorage, which hides the jsdom one. A fresh stub before every test
// (tests may vi.unstubAllGlobals() for their fetch stub; that must not leave the next test on Node's storage).
beforeEach(() => {
  const stored = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
    clear: () => stored.clear(),
  })
  document.documentElement.lang = 'ar'
  document.documentElement.dir = 'rtl'
})

afterEach(() => {
  cleanup()
})
