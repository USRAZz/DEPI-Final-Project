import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LanguageProvider } from '../../app/i18n'
import { RichText } from './RichText'

function show(text: string) {
  localStorage.setItem('securefin.lang', 'ar')
  return render(
    <LanguageProvider>
      <RichText text={text} />
    </LanguageProvider>,
  )
}

describe('assistant answer text', () => {
  it('shows bold and numbered lists as formatting, and the codes in words', () => {
    const { container } = show(
      'الأسباب هي **عدم تطابق الحساب البنكي (BANK_ACCOUNT_MISMATCH)**.\n\n**القائمة:**\n1. **فاتورة 720** – *BANK_ACCOUNT_MISMATCH*\n2. **فاتورة 412** – *DUPLICATE_INVOICE*',
    )
    expect(container.textContent).not.toMatch(/BANK_ACCOUNT_MISMATCH|DUPLICATE_INVOICE|\*/)
    expect(screen.getByText('عدم تطابق الحساب البنكي').tagName).toBe('STRONG') // the bracketed code is gone, the words stay bold
    expect(container.querySelector('ol')?.children).toHaveLength(2)
    expect(screen.getByText('القائمة:').tagName).toBe('STRONG')
    expect(container.textContent).toContain('الحساب البنكي مش حساب المورد الموثّق')
  })

  it('leaves codes the app has no words for, and invoice numbers, as they are', () => {
    const { container } = show('فاتورة SF-1048 عليها SOMETHING_NEW')
    expect(container.textContent).toBe('فاتورة SF-1048 عليها SOMETHING_NEW')
  })
})
