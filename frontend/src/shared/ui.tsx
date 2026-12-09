import type { ReactNode } from 'react'
import { ApiError } from '../api/client'
import type { ApprovalStatus, InvoiceStatus, RiskLevel } from '../api/types'
import { useShellT } from '../app/i18n'
import { AlertIcon, BankIcon, CheckIcon, PenIcon, UserIcon, XIcon } from './icons'

export function PageHeader({ title, subtitle, children }: { title: ReactNode; subtitle?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page__head">
      <div className="page__heading">
        <h1 className="page__title">{title}</h1>
        {subtitle && <p className="page__subtitle">{subtitle}</p>}
      </div>
      {children && <div className="page__actions">{children}</div>}
    </div>
  )
}

export function Card({ title, actions, children, tone, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; tone?: 'warn' | 'danger' | 'accent'; className?: string }) {
  return (
    <section className={['card', tone && `card--${tone}`, className].filter(Boolean).join(' ')}>
      {(title || actions) && (
        <div className="card__head">
          {title && <h2 className="card__title">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  )
}

export type Tone = 'danger' | 'warn' | 'ok' | 'neutral' | 'info'

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`badge badge--${tone}`}>{children}</span>
}

const RISK_TONE = { high: 'danger', medium: 'warn', low: 'ok' } as const

export function RiskBadge({ level }: { level: RiskLevel }) {
  const t = useShellT()
  return <Badge tone={RISK_TONE[level]}>{t(`risk.${level}`)}</Badge>
}

const STATUS_TONE: Record<InvoiceStatus, Tone> = {
  VALIDATED: 'ok',
  'NEEDS-REVIEW': 'warn',
  FLAGGED: 'danger',
  VENDOR_CHANGE_PENDING: 'warn',
  PENDING_APPROVAL: 'info',
  PAID_SIMULATED: 'ok',
  REJECTED: 'neutral',
}

export function StatusBadge({ status }: { status: InvoiceStatus }) {
  const t = useShellT()
  return <Badge tone={STATUS_TONE[status] ?? 'neutral'}>{t(`status.${status}`, { defaultValue: status })}</Badge>
}

const APPROVAL_TONE: Record<ApprovalStatus, Tone> = { PENDING_APPROVAL: 'warn', APPROVED: 'ok', REJECTED: 'danger', EXPIRED: 'neutral' }

export function ApprovalBadge({ status }: { status: ApprovalStatus }) {
  const t = useShellT()
  return <Badge tone={APPROVAL_TONE[status]}>{t(`approval.${status}`)}</Badge>
}

/** Issue codes (TOTAL_MISMATCH, ...) in words; unknown codes stay as they are. */
export function IssueList({ codes }: { codes: string[] }) {
  const t = useShellT()
  if (!codes.length) return null
  return (
    <ul className="chips">
      {codes.map((c) => (
        <li key={c} className="chip">
          {t(`issue.${c}`, { defaultValue: c })}
        </li>
      ))}
    </ul>
  )
}

/** Codes, IBANs and invoice numbers are always left-to-right, even inside Arabic text. */
export function Ltr({ children }: { children: ReactNode }) {
  return (
    <bdi dir="ltr" className="ltr">
      {children}
    </bdi>
  )
}

export function Loading() {
  const t = useShellT()
  return (
    <div className="loading" role="status">
      <span className="spinner" aria-hidden="true" />
      <span className="muted">{t('loading')}</span>
    </div>
  )
}

export function LoadError({ error }: { error: Error }) {
  const t = useShellT()
  return (
    <p className="banner banner--danger" role="alert">
      {t('loadError')} <span className="muted">({error.message})</span>
    </p>
  )
}

/** A refusal with its reasons (the gateway's, the api's). */
export function ErrorBanner({ error, onClose }: { error: unknown; onClose?: () => void }) {
  const t = useShellT()
  if (!error) return null
  const api = error instanceof ApiError ? error : null
  const title = api ? t(`error.${api.status}`, { defaultValue: t('error.generic') }) : t('error.generic')
  const reasons = api ? api.reasons : [error instanceof Error ? error.message : String(error)]
  return (
    <div className="banner banner--danger" role="alert">
      <span className="text-danger">
        <AlertIcon />
      </span>
      <span className="alert__text">
        <span className="banner__title">{title}</span>
        <ul className="plain-list small">
          {reasons.map((r) => (
            <li key={r} dir="auto">
              {r}
            </li>
          ))}
        </ul>
      </span>
      {onClose && (
        <button type="button" className="btn btn--small btn--ghost" onClick={onClose}>
          {t('close')}
        </button>
      )}
    </div>
  )
}

export function Notice({ children, tone = 'ok' }: { children: ReactNode; tone?: 'ok' | 'warn' | 'info' }) {
  return (
    <p className={`notice notice--${tone}`} role="status">
      {children}
    </p>
  )
}

export function Empty({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty__title">{title}</p>
      {children}
    </div>
  )
}

export function Tabs<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: ReactNode; count?: number }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" role="tab" aria-selected={value === o.value} className="tabs__tab" onClick={() => onChange(o.value)}>
          {o.label}
          {o.count !== undefined && <span className="tabs__count">{o.count}</span>}
        </button>
      ))}
    </div>
  )
}

type Seal = { state: 'done' | 'you' | 'no' | 'wait'; label: string; icon: ReactNode }

/**
 * The approval chain, Sakk's signature element: read, checked, then one seal per approver the policy asks for, then
 * the bank. Filled seals are done, the ember seal is the signed-in user's turn, a red one is a rejection.
 */
export function ApprovalChain({
  received,
  required,
  status,
  myTurn = false,
  paid = false,
  note,
}: {
  received: number
  required: number
  status: ApprovalStatus
  myTurn?: boolean
  paid?: boolean
  note?: ReactNode
}) {
  const t = useShellT()
  const seals: Seal[] = [
    { state: 'done', label: t('chain.read'), icon: <CheckIcon size={12} weight="bold" /> },
    { state: 'done', label: t('chain.checked'), icon: <CheckIcon size={12} weight="bold" /> },
  ]
  for (let i = 0; i < Math.max(required, 1); i++) {
    if (i < received) seals.push({ state: 'done', label: t('chain.signed'), icon: <CheckIcon size={12} weight="bold" /> })
    else if (i === received && status === 'REJECTED') seals.push({ state: 'no', label: t('chain.rejected'), icon: <XIcon size={12} weight="bold" /> })
    else if (i === received && status === 'PENDING_APPROVAL' && myTurn) seals.push({ state: 'you', label: t('chain.you'), icon: <PenIcon size={12} /> })
    else seals.push({ state: 'wait', label: t('chain.approver'), icon: <UserIcon size={12} /> })
  }
  seals.push({ state: paid ? 'done' : 'wait', label: t('chain.bank'), icon: paid ? <CheckIcon size={12} weight="bold" /> : <BankIcon size={12} /> })
  const summary = seals.map((x) => `${x.label}${x.state === 'done' ? ` (${t('chain.done')})` : ''}`).join('، ')
  return (
    <div>
      <div className="chain" role="img" aria-label={summary}>
        {seals.map((x, i) => (
          <span key={i} style={{ display: 'contents' }}>
            {i > 0 && <span className={`chain__link${x.state === 'done' ? ' chain__link--done' : ''}`} />}
            <span className={`seal${x.state === 'wait' ? '' : ` seal--${x.state}`}`} title={x.label}>{x.icon}</span>
          </span>
        ))}
      </div>
      {note && <div className="chain__note">{note}</div>}
    </div>
  )
}
