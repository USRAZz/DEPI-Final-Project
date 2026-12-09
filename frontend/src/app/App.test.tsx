import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { installFakeApi } from '../test/fakeApi'
import { AppRoutes } from './App'
import { AuthProvider } from './auth'
import { LanguageProvider } from './i18n'

let api: ReturnType<typeof installFakeApi>

beforeEach(() => {
  api = installFakeApi()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

function renderAt(path: string) {
  return render(
    <LanguageProvider>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </LanguageProvider>,
  )
}

describe('sign-in', () => {
  it('sends a signed-out visitor to the sign-in page', async () => {
    renderAt('/payments')
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })

  it('signs in with a demo account, stores the token and opens the dashboard', async () => {
    renderAt('/')
    await userEvent.click(await screen.findByRole('button', { name: /accountant1@example.com/ }))
    await userEvent.click(screen.getByRole('button', { name: 'دخول' }))
    expect(await within(await screen.findByRole('navigation', { name: 'القائمة الرئيسية' })).findByRole('link', { name: 'الرئيسية', current: 'page' })).toBeInTheDocument()
    expect(localStorage.getItem('token')).toBe('token-3')
    // every later call carries the JWT
    await waitFor(() => expect(api.calls.find((c) => c.path === '/dashboard')?.headers.Authorization).toBe('Bearer token-3'))
  })

  it('shows the refusal for a wrong password', async () => {
    renderAt('/login')
    await userEvent.type(await screen.findByLabelText('البريد الإلكتروني'), 'accountant1@example.com')
    await userEvent.type(screen.getByLabelText('كلمة السر'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'دخول' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('wrong e-mail or password')
  })

  it('signs out', async () => {
    api.signInAs('admin')
    renderAt('/')
    await userEvent.click(await screen.findByRole('button', { name: 'قائمة الحساب' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'تسجيل الخروج' }))
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(localStorage.getItem('token')).toBeNull()
  })
})

describe('app shell', () => {
  it('opens in Arabic and switches to English', async () => {
    api.signInAs('admin')
    renderAt('/')
    expect(await within(await screen.findByRole('navigation', { name: 'القائمة الرئيسية' })).findByRole('link', { name: 'الرئيسية', current: 'page' })).toBeInTheDocument()
    expect(document.documentElement.dir).toBe('rtl')
    await userEvent.click(screen.getByRole('button', { name: 'قائمة الحساب' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'English' }))
    expect(await within(await screen.findByRole('navigation', { name: 'Main menu' })).findByRole('link', { name: 'Home', current: 'page' })).toBeInTheDocument()
    expect(document.documentElement.dir).toBe('ltr')
  })

  it('shows the company from the api and the dashboard numbers from the api', async () => {
    api.signInAs('admin')
    renderAt('/')
    expect(await screen.findByText('القافلة للتجارة والتوريدات')).toBeInTheDocument()
    expect(await screen.findByText('Safwa Stationery')).toBeInTheDocument()
    expect(document.querySelector('.metric__value')).toHaveTextContent('٨٬٨٠٠')
    // the admin did not create PR-0187, so it is the admin's turn to sign it
    expect(screen.getAllByRole('link', { name: 'راجِع ووقّع' })).toHaveLength(1)
  })

  it('hides pages a role may not open', async () => {
    api.signInAs('viewer')
    renderAt('/')
    const nav = await screen.findByRole('navigation', { name: 'القائمة الرئيسية' })
    await within(nav).findByRole('link', { name: 'الفواتير' })
    // Control is the admin's, the audit log the admin's and approver's: a viewer sees neither
    expect(within(nav).queryByRole('link', { name: 'الرقابة' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'قائمة الحساب' }))
    expect(screen.queryByRole('menuitem', { name: 'الرقابة' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'سجل المراجعة' })).not.toBeInTheDocument()
  })

  it.each([
    ['viewer', '/audit'],
    ['accountant1', '/audit'], // accountants prepare the payments the log records
    ['approver', '/security'], // Control is the admin's
  ] as const)('refuses a page the role may not open (%s on %s)', async (role, path) => {
    api.signInAs(role)
    renderAt(path)
    expect(await screen.findByText('الصفحة دي مش متاحة لدورك.')).toBeInTheDocument()
  })

  it('shows the not-found page for an unknown path', async () => {
    api.signInAs('admin')
    renderAt('/no-such-page')
    expect(await screen.findByText('الصفحة دي مش موجودة.')).toBeInTheDocument()
  })
})

describe('payment approval', () => {
  it('lets a different user approve through the api', async () => {
    api.signInAs('approver')
    renderAt('/payments/187')
    const approve = await screen.findByRole('button', { name: 'اعتماد وتوقيع' })
    expect(approve).toBeEnabled()
    await userEvent.click(approve)
    expect(await screen.findByText('اتسجّل اعتمادك. البوابة هتراجع الطلب تاني قبل التنفيذ.')).toBeInTheDocument()
    expect(api.calls.find((c) => c.path === '/payment-requests/187/approvals')?.body).toEqual({ approved: true, comment: '' })
  })

  it('does not offer approval to the creator (maker-checker)', async () => {
    api.signInAs('accountant1')
    renderAt('/payments/187')
    expect(await screen.findByRole('button', { name: 'اعتماد وتوقيع' })).toBeDisabled()
    expect(screen.getByText('انت اللي عملت الطلب ده، فما ينفعش تعتمده.')).toBeInTheDocument()
  })
})

describe('invoices', () => {
  it('flags a possible duplicate and a low-confidence field', async () => {
    api.signInAs('accountant1')
    renderAt('/invoices/412')
    expect(await screen.findByRole('alert')).toHaveTextContent('ممكن تكون فاتورة مكررة')
    expect(screen.getAllByText('مش متأكدين منها، راجعها')).toHaveLength(1)
    expect(screen.getByText(/مفيش ملف متخزن للفاتورة دي/)).toBeInTheDocument()
  })

  it('uploads a file and shows the result', async () => {
    api.signInAs('accountant1')
    renderAt('/invoices?upload=1')
    const input = await screen.findByLabelText('اختار ملف')
    await userEvent.upload(input, new File(['%PDF-1.4'], 'invoice.pdf', { type: 'application/pdf' }))
    expect(await screen.findByText(/اتسجّلت الفاتورة/)).toBeInTheDocument()
    const call = api.calls.find((c) => c.path === '/v1/invoices/upload')!
    expect(call.method).toBe('POST')
    expect(call.body).toBeInstanceOf(FormData)
  })
})

describe('bank file', () => {
  it('downloads the CSV for an accountant', async () => {
    api.signInAs('accountant1')
    renderAt('/payments')
    await userEvent.click(await screen.findByRole('button', { name: 'ملف البنك: المدفوع' }))
    expect(await screen.findByText(/securefin-paid-test.csv/)).toBeInTheDocument()
  })

  it('is not offered to a viewer', async () => {
    api.signInAs('viewer')
    renderAt('/payments')
    await screen.findByText('Safwa Stationery')
    expect(screen.queryByRole('button', { name: 'ملف البنك: المدفوع' })).not.toBeInTheDocument()
  })
})

describe('bank account change', () => {
  // The sample account's hold ends at 2026-11-04T19:15Z.
  async function tickAllChecks() {
    for (const box of screen.getAllByRole('checkbox')) await userEvent.click(box)
  }

  it('keeps confirm locked during the hold even when every check is done', async () => {
    vi.useFakeTimers({ now: new Date('2026-11-03T12:00:00Z'), shouldAdvanceTime: true })
    api.signInAs('approver')
    renderAt('/vendors/2/bank-change')
    const confirm = await screen.findByRole('button', { name: 'تأكيد الحساب الجديد' })
    await tickAllChecks()
    expect(confirm).toBeDisabled()
  })

  it('confirms after the hold once every check is done', async () => {
    vi.useFakeTimers({ now: new Date('2026-11-05T12:00:00Z'), shouldAdvanceTime: true })
    api.signInAs('approver')
    renderAt('/vendors/2/bank-change')
    const confirm = await screen.findByRole('button', { name: 'تأكيد الحساب الجديد' })
    expect(confirm).toBeDisabled()
    await tickAllChecks()
    expect(confirm).toBeEnabled()
    await userEvent.click(confirm)
    expect(await screen.findByText(/اتأكد الحساب الجديد/)).toBeInTheDocument()
    expect(api.calls.find((c) => c.path === '/vendors/2/bank-change/confirm')?.body).toEqual({
      checks: { calledKnownNumber: true, voiceConfirmed: true, bankLetter: true },
    })
  })
})

describe('settings and audit', () => {
  it('lets the admin invite a user and shows the temporary password once', async () => {
    api.signInAs('admin')
    renderAt('/settings')
    await userEvent.type(await screen.findByLabelText('الاسم', { selector: '#inv-name' }), 'Hala')
    await userEvent.type(screen.getByLabelText('البريد', { selector: '#inv-email' }), 'hala@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'ادعُ مستخدم' }))
    expect(await screen.findByText('Sf-temp-123')).toBeInTheDocument()
  })

  it('shows the audit chain status and entries', async () => {
    api.signInAs('approver')
    renderAt('/audit')
    expect(await screen.findByText('السلسلة سليمة · 2 قيد')).toBeInTheDocument()
    expect(screen.getAllByText('تصدير ملف البنك').length).toBeGreaterThan(0)
  })
})
