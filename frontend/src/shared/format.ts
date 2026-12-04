import type { Currency, Money } from '../api/types'

const LOCALES = { ar: 'ar-EG', en: 'en-US' } as const

function locale(lang: string) {
  return lang === 'ar' ? LOCALES.ar : LOCALES.en
}

export function formatNumber(value: number, lang: string, fractionDigits = 0) {
  return new Intl.NumberFormat(locale(lang), {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  }).format(value)
}

const ARABIC = /[؀-ۿ]/

/**
 * Vendor names can be bilingual, "Arabic / English" as Egyptian invoices print them (and as the vendor match
 * needs them). Show the part in the user's language; a name with one language is shown as it is.
 */
export function vendorName(name: string | null | undefined, lang: string): string {
  if (!name) return ''
  const parts = name.split(' / ').map((p) => p.trim()).filter(Boolean)
  if (parts.length !== 2 || ARABIC.test(parts[0]) === ARABIC.test(parts[1])) return name
  const [arabic, other] = ARABIC.test(parts[0]) ? parts : [parts[1], parts[0]]
  return lang === 'ar' ? arabic : other
}

const CURRENCY_AR: Record<Currency, string> = { EGP: 'ج.م', USD: 'دولار', EUR: 'يورو' }

/** Money arrives from the API as a decimal string; it is only converted to a number for display. */
export function formatMoney(money: Money, lang: string) {
  const amount = formatNumber(Number(money.amount), lang, 2)
  return lang === 'ar' ? `${amount} ${CURRENCY_AR[money.currency] ?? money.currency}` : `${money.currency} ${amount}`
}

export function formatDate(iso: string, lang: string) {
  return new Intl.DateTimeFormat(locale(lang), { dateStyle: 'medium' }).format(new Date(iso))
}

export function formatDateTime(iso: string, lang: string) {
  return new Intl.DateTimeFormat(locale(lang), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso))
}

/** Groups an IBAN in fours and hides the middle, e.g. "EG38 0019 0005 •••• •••• •••1 8000 2". */
export function maskIban(iban: string) {
  const visible = iban.slice(0, 12) + '•'.repeat(iban.length - 18) + iban.slice(-6)
  return visible.replace(/(.{4})/g, '$1 ').trim()
}

/** A record id for people to read, e.g. displayId('PR', 187) gives "PR-0187". */
export function displayId(prefix: string, id: number) {
  return `${prefix}-${String(id).padStart(4, '0')}`
}

/** An amount and currency as the api sends them (decimal string + code). */
export function formatAmount(amount: string | number, currency: string, lang: string) {
  return formatMoney({ amount: String(amount), currency: (currency as Currency) ?? 'EGP' }, lang)
}

/** "2026-11" -> "Nov 2026" / "نوفمبر ٢٠٢٦" */
export function formatMonth(month: string, lang: string) {
  const [y, m] = month.split('-').map(Number)
  return new Intl.DateTimeFormat(locale(lang), { month: 'short', year: 'numeric' }).format(new Date(Date.UTC(y, m - 1, 15)))
}
