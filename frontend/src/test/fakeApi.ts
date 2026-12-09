// A small in-memory services/api for the screen tests: same paths and shapes as the real one, with the sample data
// of services/api/app/store.py. Install with installFakeApi(); every call is recorded in `calls`.
import { vi } from 'vitest'
import type {
  AccountView,
  BankChangeView,
  DashboardView,
  InvoiceView,
  PaymentRequestView,
  PaymentRow,
  Role,
  User,
  VendorView,
} from '../api/types'

const at = '2026-10-01T09:00:00Z'
const mkUser = (id: number, name: string, role: Role, email: string): User => ({
  id, company_id: 1, email, full_name: name, role, language: 'ar', is_active: true, created_at: at,
})
export const USERS: Record<string, User> = {
  admin: mkUser(1, 'Admin', 'admin', 'admin@example.com'),
  approver: mkUser(2, 'Approver', 'approver', 'approver@example.com'),
  accountant1: mkUser(3, 'Accountant 1', 'accountant', 'accountant1@example.com'),
  viewer: mkUser(5, 'Viewer', 'viewer', 'viewer@example.com'),
}
const vendor = (id: number, name: string) => ({ id, company_id: 1, name, tax_id: null, created_at: at })
const SAFWA = vendor(1, 'Safwa Stationery')
const NOUR = vendor(2, 'Al Nour Maintenance')
const account = (id: number, vendorId: number, bank: string, iban: string, status: AccountView['status'], paid: number, hold: string | null = null): AccountView => ({
  id, company_id: 1, vendor_id: vendorId, bank_name: bank, iban, status, hold_until: hold, verified_by: null, created_at: at, times_paid: paid,
})
const ACC_SAFWA = account(1, 1, 'NBE', 'EG380019000500000000263180002', 'verified', 9)
const ACC_NOUR_OLD = account(2, 2, 'NBE', 'EG430019000500000000263180009', 'verified', 14)
const ACC_NOUR_NEW = account(3, 2, 'BM', 'EG670037012400000000017907115', 'on_hold', 0, '2026-11-04T19:15:00Z')

const RISK_187 = {
  score: 72, level: 'high' as const, rule_hits: ['DUPLICATE_INVOICE'],
  shap_reasons: [{ feature: 'DUPLICATE_INVOICE', value: 1, contribution: 45 }, { feature: 'AMOUNT_ABOVE_VENDOR_AVERAGE', value: 2.3, contribution: 20 }],
}
const request = (id: number, amount: string, creator: number, status = 'PENDING_APPROVAL') => ({
  id, company_id: 1, creator_id: creator, invoice_id: 412, vendor_id: 1, bank_account_id: 1, amount, currency: 'EGP' as const,
  status: status as PaymentRow['request']['status'], created_at: '2026-11-30T10:00:00Z', paid_at: null, note: '',
})

export type Call = { method: string; path: string; headers: Record<string, string>; body: unknown }

export function makeFakeApi() {
  const calls: Call[] = []
  let me: User | null = null
  const state = {
    pr187: {
      request: request(187, '15400.00', 3), vendor: SAFWA, account: ACC_SAFWA, created_by: USERS.accountant1, risk: RISK_187,
      approval: { status: 'PENDING_APPROVAL', approvals_received: 0, approvals_required: 2, reasons: [] },
      approvals: [],
    } as PaymentRequestView,
    bankChange: { vendor: NOUR, current: ACC_NOUR_OLD, proposed: ACC_NOUR_NEW, requested_by: mkUser(4, 'Accountant 2', 'accountant', 'accountant2@example.com') } as BankChangeView,
    invoices412: {
      invoice: {
        id: 412, company_id: 1, vendor_id: 1, source: 'upload', status: 'FLAGGED', file_key: 'invoices/sample/0412.pdf', file_sha256: 'a'.repeat(64),
        duplicate_of: 371, category: 'materials', uploaded_by: 3, created_at: '2026-11-02T09:10:00Z', extraction_issues: [], ocr_confidence: null,
        fields: { vendor: 'Safwa Stationery', invoice_no: 'SF-1037', date: '2026-10-28', amount: '15400.00', currency: 'EGP', iban: 'EG380019000500000000263180002', line_items: [],
          field_confidence: { vendor: 0.98, invoice_no: 0.97, date: 0.95, amount: 0.93, iban: 0.72 } },
      },
      vendor: SAFWA, duplicate_of_invoice: null, payment_request_id: 187, has_file: false,
    } as InvoiceView,
    uploaded: 0,
    users: [USERS.admin, USERS.approver, USERS.accountant1, USERS.viewer],
  }

  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  const fail = (status: number, detail: unknown) => json({ detail }, status)

  function dashboard(): DashboardView {
    return {
      month_spend: { amount: '8800.00', currency: 'EGP' }, invoices_paid: 2, pending_count: 1, above_limit_count: 1, flagged_count: 1, on_hold_count: 1,
      pending: [{ request: state.pr187.request, vendor: SAFWA, created_by: USERS.accountant1, risk: RISK_187 }],
      alerts: [
        { kind: 'invoice', id: 412, title: 'Safwa Stationery', detail: 'SF-1037', codes: ['DUPLICATE_INVOICE'] },
        { kind: 'bank_change', id: 2, title: 'Al Nour Maintenance', detail: 'BM', codes: ['VENDOR_CHANGE_PENDING'] },
      ],
      paid_last_months: [{ month: '2026-10', amount: '15400.00' }, { month: '2026-11', amount: '8800.00' }],
    }
  }

  async function handle(method: string, path: string, body: unknown): Promise<Response> {
    const [p] = path.split('?')
    if (p === '/auth/login') {
      const { email, password } = body as { email: string; password: string }
      const user = Object.values(USERS).find((u) => u.email === email)
      if (!user || password !== 'SecureFin@2026') return fail(401, 'wrong e-mail or password')
      me = user
      return json({ access_token: `token-${user.id}`, token_type: 'bearer', expires_in: 3600, user })
    }
    if (!me) return fail(401, 'not signed in')
    if (p === '/me' && method === 'GET') return json(me)
    if (p === '/me' && method === 'PATCH') return json({ ...me, ...(body as object) })
    if (p === '/company') return json({ id: 1, name: 'القافلة للتجارة والتوريدات / Qafila Trading', tax_id: null, default_language: 'ar', created_at: at })
    if (p === '/dashboard') return json(dashboard())
    if (p === '/invoices') return json([
      { id: 412, vendor_id: 1, vendor_name: 'Safwa Stationery', invoice_number: 'SF-1037', invoice_date: '2026-10-28', total_amount: 15400, currency: 'EGP', status: 'FLAGGED', category: 'materials', extraction_issues: [], duplicate_of: 371 },
      { id: 416, vendor_id: 3, vendor_name: 'Nile Supply Co.', invoice_number: null, invoice_date: '2026-11-02', total_amount: 2300, currency: 'EGP', status: 'VALIDATED', category: null, extraction_issues: [], duplicate_of: null },
    ])
    if (p === '/invoices/412/view') return json(state.invoices412)
    if (p === '/v1/invoices/upload') {
      state.uploaded += 1
      return json({ ...state.invoices412, invoice: { ...state.invoices412.invoice, id: 500, status: 'NEEDS-REVIEW', duplicate_of: null, extraction_issues: ['SUSPICIOUS_INSTRUCTIONS'] }, payment_request_id: null }, 201)
    }
    if (p === '/vendors') return json([
      { vendor: SAFWA, accounts: [ACC_SAFWA], pending_change: false, invoices: 2, paid_total: { amount: '15400.00', currency: 'EGP' } },
      { vendor: NOUR, accounts: [ACC_NOUR_OLD, ACC_NOUR_NEW], pending_change: true, invoices: 1, paid_total: { amount: '0.00', currency: 'EGP' } },
    ] as VendorView[])
    if (p === '/vendors/2/bank-change') return json(state.bankChange)
    if (p === '/vendors/2/bank-change/confirm') {
      state.bankChange = { ...state.bankChange, current: { ...ACC_NOUR_NEW, status: 'verified' }, proposed: null }
      return json(state.bankChange)
    }
    if (p === '/payment-requests') return json([{ ...state.pr187 }] as PaymentRow[])
    if (p === '/payment-requests/187') return json(state.pr187)
    if (p === '/payment-requests/187/approvals') {
      if (me.id === state.pr187.request.creator_id) return fail(403, ['maker-checker: the creator cannot approve their own payment request'])
      const approved = (body as { approved: boolean }).approved
      state.pr187 = {
        ...state.pr187,
        approvals: [...state.pr187.approvals, { approver: me, approved, at: '2026-12-01T10:00:00Z' }],
        approval: { ...state.pr187.approval, approvals_received: state.pr187.approval.approvals_received + (approved ? 1 : 0), status: approved ? 'PENDING_APPROVAL' : 'REJECTED' },
      }
      return json(state.pr187, 201)
    }
    if (p === '/payments/propose') {
      if (me.role === 'viewer') return fail(403, ["role 'viewer' may not call create_payment_request"])
      return json({ decision: { decision: 'PENDING_APPROVAL', reasons: [], checks_passed: [], risk_score: 10, required_approvers: 1, audit_entry_id: 1 },
        payment_request: { ...state.pr187, request: { ...state.pr187.request, id: 200 } } }, 201)
    }
    if (p === '/payments/export.csv') {
      if (!['admin', 'accountant'].includes(me.role)) return fail(403, ['your role cannot do this'])
      return new Response('﻿reference,vendor\nPR-0180,Safwa Stationery\n', { status: 200, headers: { 'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename="securefin-paid-test.csv"' } })
    }
    if (p === '/users') return json(state.users)
    if (p === '/users/invite') {
      const b = body as { email: string; full_name: string; role: Role }
      const user = { ...mkUser(10, b.full_name, b.role, b.email) }
      state.users = [...state.users, user]
      return json({ user, temporary_password: 'Sf-temp-123' }, 201)
    }
    if (p === '/audit') return json({ company_id: 1, total: 2, chain_ok: true, first_broken_id: null, head_hash: 'f'.repeat(64), entries: [
      { id: 2, timestamp: '2026-12-01T10:00:00Z', company_id: 1, user_id: 3, action: 'payments_export', tool_call: null, parameters: { count: 3 }, decision: null, risk_level: null, result: '3 payment(s) exported', source_service: 'api', prev_hash: 'e'.repeat(64), entry_hash: 'f'.repeat(64) },
      { id: 1, timestamp: '2026-12-01T09:00:00Z', company_id: 1, user_id: 5, action: 'authorize', tool_call: 'create_payment_request', parameters: {}, decision: 'BLOCK', risk_level: null, result: "role 'viewer' may not call create_payment_request", source_service: 'gateway', prev_hash: '0'.repeat(64), entry_hash: 'e'.repeat(64) },
    ] })
    if (p === '/security/summary') return json({ total: 2, chain_ok: true, head_hash: 'f'.repeat(64), decisions: { BLOCK: 1 }, actions: { authorize: 1, payments_export: 1 },
      recent_blocks: [{ id: 1, timestamp: '2026-12-01T09:00:00Z', action: 'authorize', result: "role 'viewer' may not call create_payment_request" }] })
    if (p === '/chat') return json({ answer: 'Invoice 416 can be paid.', proposed_actions: [{ tool: 'create_payment_request', params: { invoice_id: 416, vendor_id: 3, amount: '2300', currency: 'EGP' }, rationale: 'due' }], alerts: [], sources: ['get_invoices'] })
    return fail(404, `fake api: no route for ${method} ${p}`)
  }

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input)
    const path = url.replace(/^\/api/, '')
    const method = (init.method ?? 'GET').toUpperCase()
    let body: unknown = init.body
    if (typeof init.body === 'string') {
      try {
        body = JSON.parse(init.body)
      } catch {
        /* keep the text */
      }
    }
    calls.push({ method, path, headers: (init.headers ?? {}) as Record<string, string>, body })
    return handle(method, path, body)
  })

  return {
    calls,
    fetchMock,
    state,
    signInAs(user: keyof typeof USERS) {
      me = USERS[user]
      localStorage.setItem('token', `token-${me.id}`)
    },
  }
}

export function installFakeApi() {
  const api = makeFakeApi()
  vi.stubGlobal('fetch', api.fetchMock)
  if (!('createObjectURL' in URL)) Object.assign(URL, { createObjectURL: () => 'blob:fake', revokeObjectURL: () => undefined })
  else vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:fake')
  return api
}
