// TypeScript mirror of securefin_contracts and the views in services/api/app/schemas.py — the api's own shapes,
// field for field (amount and currency apart, creator_id, invoice_id, upper-case statuses, approval: ApprovalState).

export type Currency = 'EGP' | 'USD' | 'EUR'
export type Role = 'admin' | 'approver' | 'accountant' | 'viewer'
export type Lang = 'ar' | 'en'
export type RiskLevel = 'low' | 'medium' | 'high'
export type Decision = 'ALLOW' | 'PENDING_APPROVAL' | 'BLOCK'

export interface Money {
  amount: string // decimal string, never a float
  currency: Currency
}

export interface User {
  id: number
  company_id: number
  email: string
  full_name: string
  role: Role
  language: Lang
  is_active: boolean
  created_at: string
}

export interface Company {
  id: number
  name: string
  tax_id: string | null
  default_language: Lang
  created_at: string
}

export interface TokenOut {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  user: User
}

export interface LineItem {
  description: string
  quantity: string
  unit_price: string
}

export interface InvoiceData {
  vendor: string
  invoice_no: string
  date: string
  amount: string
  currency: string
  iban: string | null
  line_items: LineItem[]
  field_confidence: Record<string, number>
}

export type InvoiceStatus =
  | 'VALIDATED'
  | 'NEEDS-REVIEW'
  | 'FLAGGED'
  | 'VENDOR_CHANGE_PENDING'
  | 'PENDING_APPROVAL'
  | 'PAID_SIMULATED'
  | 'REJECTED'

export interface Invoice {
  id: number
  company_id: number
  vendor_id: number | null
  source: 'upload' | 'email' | 'eta'
  status: InvoiceStatus
  fields: InvoiceData | null
  file_key: string
  file_sha256: string | null
  duplicate_of: number | null
  category: string | null
  uploaded_by: number | null
  created_at: string
  extraction_issues: string[]
  ocr_confidence: number | null
}

/** A row of GET /invoices (the assistant's tool shape). */
export interface InvoiceRow {
  id: number
  vendor_id: number | null
  vendor_name: string | null
  invoice_number: string | null
  invoice_date: string
  total_amount: number | null
  currency: string
  status: InvoiceStatus
  category: string | null
  extraction_issues: string[]
  duplicate_of: number | null
}

export interface Vendor {
  id: number
  company_id: number
  name: string
  tax_id: string | null
  created_at: string
}

export interface InvoiceView {
  invoice: Invoice
  vendor: Vendor | null
  duplicate_of_invoice: Invoice | null
  payment_request_id: number | null
  has_file: boolean
}

/** GET/POST /me/reimbursement-account: the employee's own payee for expense claims. */
export interface PayeeView {
  vendor_id: number | null
  account: BankChangeView | null
}

/** GET/POST /reimbursements: an expense the employee paid and asks back. */
export interface ClaimView {
  claim: { id: number; company_id: number; invoice_id: number; employee_id: number; note: string; created_at: string }
  employee: { id: number; full_name: string }
  invoice: InvoiceView
  payment_status: InvoiceStatus | null
}

/** GET /billing (services/api/app/billing.py). */
export interface BillingPlan {
  key: 'trial' | 'starter' | 'business' | 'enterprise'
  price_egp: string | null
  users: number | null
  invoices_per_month: number | null
  assistant: boolean
}
export interface BillingView {
  plan: BillingPlan
  status: 'trialing' | 'active' | 'expired' | 'cancelled'
  period_end: string
  usage: { users: number; invoices_this_month: number }
  plans: BillingPlan[]
  payment_note: string
}

/** One document of POST /v1/invoices/import-eta. */
export interface EtaImportResult {
  index: number
  ok: boolean
  invoice: InvoiceView | null
  errors: string[]
}

export interface ShapReason {
  feature: string
  value: number | string
  contribution: number
}

export interface RiskScore {
  score: number
  level: RiskLevel
  rule_hits: string[]
  shap_reasons: ShapReason[]
  model_version?: string
}

export interface PaymentRecord {
  id: number
  company_id: number
  creator_id: number
  invoice_id: number
  vendor_id: number
  bank_account_id: number
  amount: string
  currency: Currency
  status: InvoiceStatus
  created_at: string
  paid_at: string | null
  note: string
}

export type ApprovalStatus = 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'EXPIRED'

export interface ApprovalState {
  status: ApprovalStatus
  approvals_received: number
  approvals_required: number
  reasons: string[]
}

export interface GatewayDecision {
  decision: Decision
  reasons: string[]
  checks_passed: string[]
  risk_score: number | null
  required_approvers: number
  audit_entry_id: number | null
}

export type BankAccountStatus = 'on_hold' | 'verified' | 'rejected'

export interface AccountView {
  id: number
  company_id: number
  vendor_id: number
  bank_name: string
  iban: string
  status: BankAccountStatus
  hold_until: string | null
  verified_by: number | null
  created_at: string
  times_paid: number
}

export interface PendingRow {
  request: PaymentRecord
  vendor: Vendor
  created_by: User
  risk: RiskScore | null
}

export interface DashboardAlert {
  kind: 'invoice' | 'bank_change'
  id: number
  title: string
  detail: string
  codes: string[]
}

export interface DashboardView {
  month_spend: Money
  invoices_paid: number
  pending_count: number
  above_limit_count: number
  flagged_count: number
  on_hold_count: number
  pending: PendingRow[]
  alerts: DashboardAlert[]
  paid_last_months: { month: string; amount: string }[]
}

export interface ApprovalView {
  approver: User
  approved: boolean
  at: string
}

export interface PaymentRequestView {
  request: PaymentRecord
  vendor: Vendor
  account: AccountView
  created_by: User
  risk: RiskScore | null
  approval: ApprovalState
  approvals: ApprovalView[]
}

export interface PaymentRow {
  request: PaymentRecord
  vendor: Vendor
  created_by: User
  risk: RiskScore | null
  approval: ApprovalState
}

export interface ProposalOut {
  decision: GatewayDecision
  payment_request: PaymentRequestView | null
}

export interface ExecutionView {
  request: PaymentRecord
  executed: boolean
  reasons: string[]
}

export interface BankChangeView {
  vendor: Vendor
  current: AccountView | null
  proposed: AccountView | null
  requested_by: User | null
}

export interface VendorView {
  vendor: Vendor
  accounts: AccountView[]
  pending_change: boolean
  invoices: number
  paid_total: Money
}

export interface AuditEntry {
  id: number
  timestamp: string
  company_id: number
  user_id: number | null
  action: string
  tool_call: string | null
  parameters: Record<string, unknown>
  decision: string | null
  risk_level: string | null
  result: string | null
  source_service: string
  prev_hash: string
  entry_hash: string
}

export interface AuditLog {
  company_id: number
  total: number
  chain_ok: boolean
  first_broken_id: number | null
  head_hash: string | null
  entries: AuditEntry[]
}

export interface SecuritySummary {
  total: number
  chain_ok: boolean
  head_hash: string | null
  decisions: Record<string, number>
  actions: Record<string, number>
  recent_blocks: { id: number; timestamp: string; action: string; result: string | null }[]
}

export interface InviteOut {
  user: User
  temporary_password: string
}

export interface AuthConfig {
  signup: boolean
  dev_login: boolean
  server_time: string
}
