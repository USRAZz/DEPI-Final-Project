// The only place pages get data from: every call goes to services/api through /api (the Vite proxy locally, a
// rewrite on Vercel). The signed-in user's JWT (localStorage.token) is sent on every call.
import type {
  AccountView,
  AuditLog,
  AuthConfig,
  BillingView,
  BankChangeView,
  ClaimView,
  Company,
  DashboardView,
  EtaImportResult,
  ExecutionView,
  InviteOut,
  Invoice,
  InvoiceRow,
  InvoiceView,
  PayeeView,
  PaymentRequestView,
  PaymentRow,
  ProposalOut,
  Role,
  SecuritySummary,
  TokenOut,
  User,
  VendorView,
} from './types'

export const API_BASE = ((import.meta.env.VITE_API_BASE as string | undefined) ?? '/api').replace(/\/$/, '')
const TOKEN_KEY = 'token'
export const AUTH_EXPIRED_EVENT = 'securefin:auth-expired'

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* storage blocked: the session lasts until the tab closes */
  }
}

export function authHeaders(): Record<string, string> {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/** An api refusal, with the reasons it gave (the gateway's reasons for a BLOCK, for example). */
export class ApiError extends Error {
  constructor(
    public status: number,
    public reasons: string[],
    public body: unknown = null,
  ) {
    super(reasons.join('; ') || `HTTP ${status}`)
    this.name = 'ApiError'
  }
}

function reasonsFrom(body: unknown, status: number): string[] {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (Array.isArray(detail)) return detail.map((d) => (typeof d === 'string' ? d : String((d as { msg?: string }).msg ?? JSON.stringify(d))))
  if (typeof detail === 'string') return [detail]
  if (detail && typeof detail === 'object' && 'message' in detail) return [String((detail as { message: unknown }).message)]
  return [`HTTP ${status}`]
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isForm = init.body instanceof FormData
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { ...(isForm || !init.body ? {} : { 'Content-Type': 'application/json' }), ...authHeaders(), ...init.headers },
  })
  if (res.status === 204) return undefined as T
  const text = await res.text()
  let body: unknown = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = text
  }
  if (!res.ok) {
    if (res.status === 401 && getToken() && !path.startsWith('/auth/')) {
      setToken(null)
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    }
    throw new ApiError(res.status, reasonsFrom(body, res.status), body)
  }
  return body as T
}

const post = <T>(path: string, body?: unknown) => request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
const patch = <T>(path: string, body: unknown) => request<T>(path, { method: 'PATCH', body: JSON.stringify(body) })
const qs = (params: Record<string, string | number | undefined | null>) => {
  const p = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
  return p.length ? `?${new URLSearchParams(p.map(([k, v]) => [k, String(v)])).toString()}` : ''
}

// ---- sign-in -------------------------------------------------------------------------------------------------------
export const login = (email: string, password: string) => post<TokenOut>('/auth/login', { email, password })
export const signup = (body: { company_name: string; full_name: string; email: string; password: string; language: string }) =>
  post<TokenOut>('/auth/signup', body)
export const getAuthConfig = () => request<AuthConfig>('/auth/config')
export const getCurrentUser = () => request<User>('/me')
export const updateMe = (body: { language?: string; full_name?: string }) => patch<User>('/me', body)
export const changePassword = (current_password: string, new_password: string) =>
  post<void>('/me/password', { current_password, new_password })
export const getCompany = () => request<Company>('/company')

// ---- dashboard, invoices -------------------------------------------------------------------------------------------
export const getDashboard = () => request<DashboardView>('/dashboard')
export const listInvoices = (filters: { status?: string; vendor_name?: string } = {}) =>
  request<InvoiceRow[]>(`/invoices${qs({ ...filters, limit: 200 })}`)
export const getInvoice = (id: number) => request<Invoice>(`/invoices/${id}`)
export const getInvoiceView = (id: number) => request<InvoiceView>(`/invoices/${id}/view`)
export function uploadInvoice(file: File) {
  const form = new FormData()
  form.append('file', file)
  return request<InvoiceView>('/v1/invoices/upload', { method: 'POST', body: form })
}
// Plan & billing
export const getBilling = () => request<BillingView>('/billing')
export const chooseBillingPlan = (plan: string) => post<BillingView>('/billing/plan', { plan })

// Expense reimbursement: my payee account (held, then confirmed by a second person) and my receipts
export const getMyPayee = () => request<PayeeView>('/me/reimbursement-account')
export const setMyPayee = (bank_name: string, iban: string) => post<PayeeView>('/me/reimbursement-account', { bank_name, iban })
export const listClaims = (mine = false) => request<ClaimView[]>(`/reimbursements${mine ? '?mine=true' : ''}`)
export function submitClaim(file: File, note: string) {
  const form = new FormData()
  form.append('file', file)
  form.append('note', note)
  return request<ClaimView>('/reimbursements', { method: 'POST', body: form })
}

/** Egyptian e-invoices (ETA document JSON): read as is and checked by code, no reader involved. */
export const importEtaInvoices = (documents: unknown) => post<EtaImportResult[]>('/v1/invoices/import-eta', documents)
export const reviewInvoice = (
  id: number,
  body: { action: 'validate' | 'not_duplicate' | 'reject'; vendor_id?: number; fields?: Record<string, string>; comment?: string },
) => post<InvoiceView>(`/invoices/${id}/review`, body)

/** The stored invoice file as an object URL (the file endpoint needs the Authorization header, so no plain link). */
export async function invoiceFileUrl(id: number): Promise<string | null> {
  const res = await fetch(`${API_BASE}/invoices/${id}/file`, { headers: authHeaders() })
  if (!res.ok) return null
  return URL.createObjectURL(await res.blob())
}

// ---- payments ------------------------------------------------------------------------------------------------------
export const listPaymentRequests = (status?: string) => request<PaymentRow[]>(`/payment-requests${qs({ status })}`)
export const getPaymentRequest = (id: number) => request<PaymentRequestView>(`/payment-requests/${id}`)
export const decidePaymentRequest = (id: number, approved: boolean, comment = '') =>
  post<PaymentRequestView>(`/payment-requests/${id}/approvals`, { approved, comment })
export const executePaymentRequest = (id: number) => post<ExecutionView>(`/payment-requests/${id}/execute`)
export const proposePayment = (params: { invoice_id: number; vendor_id: number; amount: string; currency: string }, rationale = '') =>
  post<ProposalOut>('/payments/propose', { tool: 'create_payment_request', params, rationale })

/** Downloads the bank file (CSV). Returns the file name. */
export async function downloadPaymentsCsv(status: 'paid' | 'approved' = 'paid'): Promise<string> {
  const res = await fetch(`${API_BASE}/payments/export.csv?status=${status}`, { headers: authHeaders() })
  if (!res.ok) {
    let body: unknown = null
    try {
      body = await res.json()
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, reasonsFrom(body, res.status), body)
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? `securefin-${status}.csv`
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return name
}

// ---- vendors -------------------------------------------------------------------------------------------------------
export const listVendors = () => request<VendorView[]>('/vendors')
export const getVendor = (id: number) => request<VendorView>(`/vendors/${id}`)
export const createVendor = (body: { name: string; tax_id?: string; bank_name?: string; iban?: string }) =>
  post<VendorView>('/vendors', body)
export const getBankChange = (vendorId: number) => request<BankChangeView>(`/vendors/${vendorId}/bank-change`)
export const requestBankChange = (vendorId: number, body: { bank_name: string; iban: string; reason?: string }) =>
  post<BankChangeView>(`/vendors/${vendorId}/bank-accounts`, body)
export const confirmBankChange = (vendorId: number, checks: Record<string, boolean>) =>
  post<BankChangeView>(`/vendors/${vendorId}/bank-change/confirm`, { checks })
export const rejectBankChange = (vendorId: number, reason = '') =>
  post<BankChangeView>(`/vendors/${vendorId}/bank-change/reject`, { reason })

// ---- users, audit --------------------------------------------------------------------------------------------------
export const listUsers = () => request<User[]>('/users')
export const inviteUser = (body: { email: string; full_name: string; role: Role; language: string }) =>
  post<InviteOut>('/users/invite', body)
export const updateUser = (id: number, body: { role?: Role; is_active?: boolean }) => patch<User>(`/users/${id}`, body)
export const getAudit = (limit = 200) => request<AuditLog>(`/audit${qs({ limit })}`)
export const getSecuritySummary = () => request<SecuritySummary>('/security/summary')

export type { AccountView }
