import { describe, expect, it } from 'vitest'
import { formatMoney, formatNumber, maskIban, vendorName } from './format'

describe('formatMoney', () => {
  it('uses Arabic-Indic digits and the Egyptian pound sign in Arabic', () => {
    expect(formatMoney({ amount: '15400.00', currency: 'EGP' }, 'ar')).toBe('١٥٬٤٠٠٫٠٠ ج.م')
  })

  it('puts the currency code first in English', () => {
    expect(formatMoney({ amount: '15400.5', currency: 'EGP' }, 'en')).toBe('EGP 15,400.50')
  })
})

describe('formatNumber', () => {
  it('formats in the chosen language', () => {
    expect(formatNumber(72, 'ar')).toBe('٧٢')
    expect(formatNumber(72, 'en')).toBe('72')
  })
})

describe('maskIban', () => {
  it('shows the start and end of the IBAN in groups of four', () => {
    expect(maskIban('EG380019000500000000263180002')).toBe('EG38 0019 0005 •••• •••• •••1 8000 2')
  })
})

describe('vendorName', () => {
  it('shows the part of a bilingual name in the user language', () => {
    expect(vendorName('مكتبة الصفوة / Safwa Stationery', 'ar')).toBe('مكتبة الصفوة')
    expect(vendorName('مكتبة الصفوة / Safwa Stationery', 'en')).toBe('Safwa Stationery')
    expect(vendorName('Safwa Stationery / مكتبة الصفوة', 'ar')).toBe('مكتبة الصفوة')
  })
  it('leaves a name in one language, or with a slash of its own, as it is', () => {
    expect(vendorName('Safwa Stationery', 'ar')).toBe('Safwa Stationery')
    expect(vendorName('A / B Trading', 'ar')).toBe('A / B Trading')
    expect(vendorName(null, 'en')).toBe('')
  })
})
