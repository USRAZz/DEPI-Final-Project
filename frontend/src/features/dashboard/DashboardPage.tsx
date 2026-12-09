// Home: what needs a decision today. The decision queue, with each payment's approval chain and the reasons
// behind its risk score, then the month's spend, alerts and the state of the audit chain.
import { Fragment, useState } from 'react'
import { Link } from 'react-router-dom'
import { downloadPaymentsCsv, getDashboard, getSecuritySummary, listPaymentRequests } from '../../api/client'
import type { DashboardView, PaymentRow, PendingRow, RiskScore } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { Avatar } from '../../shared/brand'
import { displayId, formatMonth, formatNumber, vendorName } from '../../shared/format'
import { AlertIcon, CaretDownIcon, CheckCircleIcon, DownloadIcon, LockIcon, SealIcon, UploadIcon } from '../../shared/icons'
import { ApprovalChain, Card, Empty, ErrorBanner, LoadError, Loading, RiskBadge } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import payAr from '../payments/locales/ar.json'
import payEn from '../payments/locales/en.json'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
const payMessages = { ar: payAr, en: payEn }

type QueueRow = PendingRow & { approval?: PaymentRow['approval'] }

const CURRENCY_AR: Record<string, string> = { EGP: 'ج.م', USD: 'دولار', EUR: 'يورو' }

/** Amount with the currency set small beside it, as in the sample. */
function Amount({ value, currency, className = 'amount' }: { value: string | number; currency: string; className?: string }) {
  const { lang } = useLanguage()
  const cur = lang === 'ar' ? (CURRENCY_AR[currency] ?? currency) : currency
  return (
    <span className={className}>
      <span className={className === 'amount' ? 'amount__cur' : 'metric__cur'}>{cur}</span>
      {formatNumber(Number(value), lang, Number(value) % 1 ? 2 : 0)}
    </span>
  )
}

function greetingKey(now: Date) {
  const h = now.getHours()
  return h < 12 ? 'hero.morning' : h < 18 ? 'hero.afternoon' : 'hero.evening'
}

/** The reasons behind a risk score, the largest first, each with its share of the total. */
function Why({ risk }: { risk: RiskScore }) {
  const t = useT(messages)
  const pay = useT(payMessages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const reasons = [...risk.shap_reasons].sort((a, b) => b.contribution - a.contribution).slice(0, 4)
  const max = Math.max(...reasons.map((r) => Math.abs(r.contribution)), 1)
  const extra = risk.rule_hits.filter((code) => !reasons.some((r) => r.feature === code))
  const label = (code: string) => pay(`risk.reasons.${code}`, { defaultValue: shell(`issue.${code}`, { defaultValue: code }) })
  return (
    <div className="why">
      <div>
        <span className="eyebrow">{t('why.title')}</span>
        {reasons.length === 0 && extra.length === 0 && <p className="muted small">{t('why.none')}</p>}
        {reasons.map((r) => (
          <div key={r.feature} className="why__reason">
            <span>{label(r.feature)}</span>
            <span className="why__pts">
              {r.contribution >= 0 ? '+' : ''}
              {formatNumber(r.contribution, 'en')}
            </span>
            <span className="why__track"><i style={{ inlineSize: `${(Math.abs(r.contribution) / max) * 100}%` }} /></span>
          </div>
        ))}
        {extra.length > 0 && (
          <ul className="chips" style={{ marginBlockStart: 10 }}>
            {extra.map((code) => <li key={code} className="chip">{label(code)}</li>)}
          </ul>
        )}
      </div>
      <div className="why__score">
        <span className="eyebrow">{t('why.score')}</span>
        <span className="why__big">
          <bdi>{formatNumber(risk.score, lang)}</bdi> <small>/ <bdi>{formatNumber(100, lang)}</bdi></small>
        </span>
        <span className="score-track" aria-hidden="true"><i style={{ insetInlineStart: `${risk.score}%` }} /></span>
        <span><RiskBadge level={risk.level} /></span>
      </div>
    </div>
  )
}

function Queue({ rows, myId, canApprove }: { rows: QueueRow[]; myId: number; canApprove: boolean }) {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const [open, setOpen] = useState<number | null>(null)
  if (rows.length === 0) return <Empty title={t('pending.empty')} />
  return (
    <div className="table-wrap">
      <table className="queue">
        <thead>
          <tr>
            <th scope="col">{t('pending.vendor')}</th>
            <th scope="col">{t('pending.amount')}</th>
            <th scope="col">{t('pending.risk')}</th>
            <th scope="col">{t('pending.chain')}</th>
            <th scope="col" className="cell-end"><span className="visually-hidden">{t('pending.action')}</span></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const id = row.request.id
            const name = vendorName(row.vendor.name, lang)
            const isOpen = open === id
            const approval = row.approval
            const myTurn = canApprove && row.created_by.id !== myId && (approval?.status ?? 'PENDING_APPROVAL') === 'PENDING_APPROVAL'
            const required = approval?.approvals_required ?? 1
            return (
              <Fragment key={id}>
                <tr className={`queue__row${isOpen ? ' queue__row--open' : ''}`}>
                  <td>
                    <div className="queue__who">
                      <Avatar name={name} size={36} square />
                      <div style={{ minInlineSize: 0 }}>
                        <button
                          type="button"
                          className="queue__name"
                          aria-expanded={isOpen}
                          aria-controls={`why-${id}`}
                          onClick={() => setOpen(isOpen ? null : id)}
                        >
                          <bdi title={row.vendor.name}>{name}</bdi>{' '}
                          {row.risk && <CaretDownIcon size={11} />}
                        </button>
                        <div className="queue__meta">
                          <span className="mono">{displayId('PR', id)}</span>
                          <span className="dot-sep" />
                          <span>{t('pending.byLabel')} <bdi>{row.created_by.full_name}</bdi></span>
                        </div>
                      </div>
                    </div>
                  </td>
                  <td><Amount value={row.request.amount} currency={row.request.currency} /></td>
                  <td>
                    {row.risk ? (
                      <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                        <RiskBadge level={row.risk.level} />
                        <span className="mono small muted">{row.risk.score}</span>
                      </span>
                    ) : (
                      <span className="muted small">—</span>
                    )}
                  </td>
                  <td className="queue__chain">
                    <ApprovalChain
                      received={approval?.approvals_received ?? 0}
                      required={required}
                      status={approval?.status ?? 'PENDING_APPROVAL'}
                      myTurn={myTurn}
                      note={required > 1 ? shell('chain.needsTwo') : undefined}
                    />
                  </td>
                  <td className="cell-end queue__act">
                    <span style={{ display: 'inline-flex', gap: 8, alignItems: 'center' }}>
                      {myTurn && <span className="yourturn">{shell('chain.you')}</span>}
                      <Link to={`/payments/${id}`} className={`btn btn--small ${myTurn ? 'btn--primary' : 'btn--outline'}`}>
                        {myTurn ? t('pending.decide') : t('pending.review')}
                      </Link>
                    </span>
                  </td>
                </tr>
                {isOpen && row.risk && (
                  <tr className="queue__detail" id={`why-${id}`}>
                    <td colSpan={5}><Why risk={row.risk} /></td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function SpendChart({ data }: { data: DashboardView['paid_last_months'] }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const values = data.map((d) => Number(d.amount))
  const max = Math.max(...values, 1)
  const peak = values.indexOf(Math.max(...values))
  const current = new Date().toISOString().slice(0, 7)
  return (
    <Card title={t('chart.title')} actions={<span className="legend small muted"><i className="legend__dot legend__dot--brand" />{t('chart.peak')}</span>}>
      <div className="bars" role="img" aria-label={t('chart.title')}>
        {data.map((d, i) => (
          <div
            key={d.month}
            className={`bars__item${i === peak ? ' bars__item--peak' : ''}${d.month === current ? ' bars__item--current' : ''}`}
          >
            <span className="bars__value">{formatNumber(Number(d.amount) / 1000, 'en', 0)}k</span>
            <span className="bars__bar" style={{ blockSize: `${Math.max(4, (Number(d.amount) / max) * 140)}px` }} />
            <span className="bars__label">{formatMonth(d.month, lang)}</span>
          </div>
        ))}
      </div>
    </Card>
  )
}

function Alerts({ alerts }: { alerts: DashboardView['alerts'] }) {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  return (
    <Card
      title={t('alerts.title')}
      className="card--flush"
      actions={alerts.length > 6 ? <Link to="/invoices" className="link small">{t('alerts.more', { n: formatNumber(alerts.length - 6, lang) })}</Link> : undefined}
    >
      {alerts.length === 0 ? (
        <Empty title={t('alerts.none')} />
      ) : (
        <div className="alert-list">
          {alerts.slice(0, 6).map((a) =>
            a.kind === 'invoice' ? (
              <Link key={`i${a.id}`} to={`/invoices/${a.id}`} className="alert alert--danger">
                <span className="alert__icon"><AlertIcon size={16} /></span>
                <span className="alert__text">
                  <span className="alert__title">{t('alerts.invoiceTitle', { vendor: vendorName(a.title, lang) })}</span>
                  <span className="muted small">
                    <bdi dir="ltr">{a.detail}</bdi> · {/* two codes can share one label (POSSIBLE_DUPLICATE, DUPLICATE_INVOICE): show it once */}
                    {[...new Set(a.codes.map((c) => shell(`issue.${c}`, { defaultValue: c })))].join('، ')}
                  </span>
                </span>
              </Link>
            ) : (
              <Link key={`b${a.id}`} to={`/vendors/${a.id}/bank-change`} className="alert alert--warn">
                <span className="alert__icon"><LockIcon size={16} /></span>
                <span className="alert__text">
                  <span className="alert__title">{t('alerts.bankTitle')}</span>
                  <span className="muted small">{t('alerts.bankBody', { vendor: vendorName(a.title, lang) })}</span>
                </span>
              </Link>
            ),
          )}
        </div>
      )}
    </Card>
  )
}

function AuditStrip() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const summary = useAsync(getSecuritySummary, [])
  if (summary.status !== 'ready') return null
  const s = summary.data
  const blocked = Object.entries(s.decisions)
    .filter(([k]) => k.toUpperCase().startsWith('BLOCK') || k.toUpperCase().startsWith('DENY'))
    .reduce((n, [, v]) => n + v, 0)
  return (
    <Link to="/security" className={`audit-strip${s.chain_ok ? '' : ' audit-strip--bad'}`}>
      {s.chain_ok ? <SealIcon size={20} /> : <AlertIcon size={20} />}
      <span>
        <strong>{s.chain_ok ? t('audit.ok') : t('audit.broken')}</strong>{' '}
        {s.total === 0 ? t('audit.empty') : t('audit.entries', { n: formatNumber(s.total, lang) })}
        {blocked > 0 && <> · {t('audit.blocked', { n: formatNumber(blocked, lang) })}</>}
      </span>
      {s.head_hash && <span className="audit-strip__end mono">{s.head_hash.slice(0, 12)}…</span>}
    </Link>
  )
}

export function DashboardPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const state = useAsync(getDashboard, [])
  const queue = useAsync(() => listPaymentRequests('PENDING_APPROVAL').catch(() => null), [])
  const [now] = useState(() => new Date())
  const exportCsv = useAction(() => downloadPaymentsCsv('paid'))
  const finance = auth.can('admin', 'accountant')
  const canApprove = auth.can('admin', 'approver')

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const d = state.data
  const user = auth.status === 'signed-in' ? auth.user : null
  const n = (value: number) => formatNumber(value, lang)

  // The dashboard lists what is pending; the payment list adds where each one is in its approval chain.
  const approvals = new Map((queue.status === 'ready' && queue.data ? queue.data : []).map((r) => [r.request.id, r.approval]))
  const rows: QueueRow[] = d.pending.map((r) => ({ ...r, approval: approvals.get(r.request.id) }))
  const myTurn = user ? rows.filter((r) => canApprove && r.created_by.id !== user.id).length : 0
  const firstName = user ? user.full_name.split(/\s+/)[0] : ''
  const firstInvoiceAlert = d.alerts.find((a) => a.kind === 'invoice')
  const firstBankAlert = d.alerts.find((a) => a.kind === 'bank_change')

  return (
    <main className="page">
      <section className="hero">
        <div>
          <span className="eyebrow">{new Intl.DateTimeFormat(lang === 'ar' ? 'ar-EG' : 'en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(now)}</span>
          <h1 className="hero__title">
            {t(greetingKey(now), { name: firstName })}{' '}
            {canApprove && myTurn > 0 ? (
              <>
                {t('hero.waitingPre')} <em>{t('hero.waitingCount', { count: myTurn, n: n(myTurn) })}</em> {t('hero.waitingPost')}
              </>
            ) : d.pending_count > 0 ? (
              <>
                <em>{t('hero.pendingCount', { count: d.pending_count, n: n(d.pending_count) })}</em> {t('hero.pendingPost')}
              </>
            ) : (
              t('hero.clear')
            )}
          </h1>
          <p className="hero__lede">{t('hero.lede')}</p>
        </div>
        {finance && (
          <div className="page__actions">
            <button type="button" className="btn btn--outline" onClick={() => void exportCsv.call()} disabled={exportCsv.busy}>
              <DownloadIcon size={16} /> {t('actions.export')}
            </button>
            <Link to="/invoices?upload=1" className="btn btn--primary">
              <UploadIcon size={16} /> {t('actions.upload')}
            </Link>
          </div>
        )}
      </section>
      <ErrorBanner error={exportCsv.error} onClose={exportCsv.clearError} />

      <section className="metrics" aria-label={t('metrics.label')}>
        <div className="metric">
          <span className="metric__label">{t('kpi.spent')}</span>
          <Amount value={d.month_spend.amount} currency={d.month_spend.currency} className="metric__value" />
          <span className="metric__foot">{t('kpi.spentNote', { count: d.invoices_paid, n: n(d.invoices_paid) })}</span>
        </div>
        <Link to="/approvals" className="metric">
          <span className="metric__label">{t('kpi.pending')}</span>
          <span className="metric__value">{n(d.pending_count)}</span>
          <span className="metric__foot">{t('kpi.pendingNote', { n: n(d.above_limit_count) })}</span>
        </Link>
        <Link to={firstInvoiceAlert ? `/invoices/${firstInvoiceAlert.id}` : '/invoices'} className="metric">
          <span className="metric__label">{t('kpi.flagged')}</span>
          <span className="metric__value" style={d.flagged_count ? { color: 'var(--crimson-ink)' } : undefined}>{n(d.flagged_count)}</span>
          <span className="metric__foot">{d.flagged_count ? t('kpi.flaggedNote') : t('kpi.none')}</span>
        </Link>
        <Link to={firstBankAlert ? `/vendors/${firstBankAlert.id}/bank-change` : '/vendors'} className="metric">
          <span className="metric__label">{t('kpi.onHold')}</span>
          <span className="metric__value" style={d.on_hold_count ? { color: 'var(--saffron-ink)' } : undefined}>{n(d.on_hold_count)}</span>
          <span className="metric__foot">
            {d.on_hold_count ? t('kpi.onHoldNote') : t('kpi.none')}
            {d.on_hold_count > 0 && <LockIcon size={14} />}
          </span>
        </Link>
      </section>

      <Card
        title={t('pending.title')}
        className="card--flush"
        actions={<Link to="/approvals" className="link small">{t('pending.all')}</Link>}
      >
        <Queue rows={rows} myId={user?.id ?? -1} canApprove={canApprove} />
      </Card>

      <div className="home-grid">
        {d.paid_last_months.length > 0 ? <SpendChart data={d.paid_last_months} /> : <Card title={t('chart.title')}><Empty title={t('chart.empty')} /></Card>}
        <Alerts alerts={d.alerts} />
      </div>

      {auth.can('admin') && <AuditStrip />}
      {d.pending.length === 0 && d.alerts.length === 0 && (
        <p className="muted small" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          <CheckCircleIcon size={16} /> {t('hero.allClear')}
        </p>
      )}
    </main>
  )
}
