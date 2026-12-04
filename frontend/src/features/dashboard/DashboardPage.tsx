import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { downloadPaymentsCsv, getDashboard } from '../../api/client'
import type { DashboardView } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { formatAmount, formatDate, formatMoney, formatMonth, formatNumber, vendorName } from '../../shared/format'
import { AlertIcon, ClockIcon, DownloadIcon, FileIcon, LockIcon, UploadIcon, WalletIcon } from '../../shared/icons'
import { Card, Empty, ErrorBanner, LoadError, Loading, PageHeader, RiskBadge } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

function Kpi({ label, value, icon, tone, foot }: { label: string; value: string; icon: ReactNode; tone?: 'warn' | 'danger'; foot: ReactNode }) {
  return (
    <Card className="kpi">
      <div className="kpi__top">
        <span className="kpi__label">{label}</span>
        <span className={`kpi__icon${tone ? ` kpi__icon--${tone}` : ''}`}>{icon}</span>
      </div>
      <span className="kpi__value">{value}</span>
      <div className="kpi__foot">{foot}</div>
    </Card>
  )
}

function SpendChart({ data }: { data: DashboardView['paid_last_months'] }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const max = Math.max(...data.map((d) => Number(d.amount)), 1)
  return (
    <Card title={t('chart.title')}>
      <div className="bars" role="img" aria-label={t('chart.title')}>
        {data.map((d) => (
          <div key={d.month} className="bars__item">
            <span className="bars__value num">{formatNumber(Number(d.amount), lang)}</span>
            <span className="bars__bar" style={{ blockSize: `${Math.max(4, (Number(d.amount) / max) * 120)}px` }} />
            <span className="bars__label muted small">{formatMonth(d.month, lang)}</span>
          </div>
        ))}
      </div>
    </Card>
  )
}

export function DashboardPage() {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const auth = useAuth()
  const state = useAsync(getDashboard, [])
  const [today] = useState(() => new Date().toISOString())
  const exportCsv = useAction(() => downloadPaymentsCsv('paid'))
  const finance = auth.can('admin', 'accountant')

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const d = state.data
  const n = (value: number) => formatNumber(value, lang)
  const firstInvoiceAlert = d.alerts.find((a) => a.kind === 'invoice')
  const firstBankAlert = d.alerts.find((a) => a.kind === 'bank_change')

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle', { date: formatDate(today, lang) })}>
        {finance && (
          <>
            <Link to="/invoices?upload=1" className="btn btn--primary">
              <UploadIcon size={16} /> {t('actions.upload')}
            </Link>
            <button type="button" className="btn btn--outline" onClick={() => void exportCsv.call()} disabled={exportCsv.busy}>
              <DownloadIcon size={16} /> {t('actions.export')}
            </button>
          </>
        )}
      </PageHeader>
      <ErrorBanner error={exportCsv.error} onClose={exportCsv.clearError} />

      <div className="grid-auto">
        <Kpi
          label={t('kpi.spent')}
          value={formatMoney(d.month_spend, lang)}
          icon={<WalletIcon />}
          foot={<span className="muted">{t('kpi.spentNote', { count: d.invoices_paid, n: n(d.invoices_paid) })}</span>}
        />
        <Kpi
          label={t('kpi.pending')}
          value={n(d.pending_count)}
          icon={<ClockIcon />}
          tone="warn"
          foot={<Link to="/approvals" className="link">{t('kpi.pendingNote', { n: n(d.above_limit_count) })}</Link>}
        />
        <Kpi
          label={t('kpi.flagged')}
          value={n(d.flagged_count)}
          icon={<FileIcon />}
          tone="danger"
          foot={firstInvoiceAlert ? <Link to={`/invoices/${firstInvoiceAlert.id}`} className="link">{t('kpi.flaggedNote')}</Link> : <span className="muted">{t('kpi.none')}</span>}
        />
        <Kpi
          label={t('kpi.onHold')}
          value={n(d.on_hold_count)}
          icon={<LockIcon />}
          foot={firstBankAlert ? <Link to={`/vendors/${firstBankAlert.id}/bank-change`} className="link">{t('kpi.onHoldNote')}</Link> : <span className="muted">{t('kpi.none')}</span>}
        />
      </div>

      <div className="row">
        <div className="col-wide">
          <Card title={t('pending.title')} className="card--flush" actions={<Link to="/payments" className="link small">{t('pending.all')}</Link>}>
            {d.pending.length === 0 ? (
              <Empty title={t('pending.empty')} />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">{t('pending.vendor')}</th>
                      <th scope="col">{t('pending.amount')}</th>
                      <th scope="col">{t('pending.requestedBy')}</th>
                      <th scope="col">{t('pending.risk')}</th>
                      <th scope="col" className="cell-end"><span className="visually-hidden">{t('pending.action')}</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.pending.map((row) => (
                      <tr key={row.request.id}>
                        <td>
                          <span className="vendor">
                            <span className="vendor__mark" aria-hidden="true">{vendorName(row.vendor.name, lang).charAt(0)}</span>
                            <bdi title={row.vendor.name}>{vendorName(row.vendor.name, lang)}</bdi>
                          </span>
                        </td>
                        <td className="num"><strong>{formatAmount(row.request.amount, row.request.currency, lang)}</strong></td>
                        <td className="muted">{row.created_by.full_name}</td>
                        <td>{row.risk && <RiskBadge level={row.risk.level} />}</td>
                        <td className="cell-end">
                          <Link to={`/payments/${row.request.id}`} className="btn btn--outline btn--small">
                            {t('pending.review')}
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          {d.paid_last_months.length > 0 && <SpendChart data={d.paid_last_months} />}
        </div>

        <div className="col-narrow">
          <Card title={t('alerts.title')} className="card--flush">
            {d.alerts.length === 0 ? (
              <Empty title={t('alerts.none')} />
            ) : (
              <div className="alert-list">
                {d.alerts.map((a) =>
                  a.kind === 'invoice' ? (
                    <Link key={`i${a.id}`} to={`/invoices/${a.id}`} className="alert alert--danger">
                      <span className="alert__icon"><AlertIcon size={16} /></span>
                      <span className="alert__text">
                        <span className="alert__title">{t('alerts.invoiceTitle', { vendor: a.title })}</span>
                        <span className="muted small">
                          <bdi dir="ltr">{a.detail}</bdi> · {a.codes.map((c) => shell(`issue.${c}`, { defaultValue: c })).join('، ')}
                        </span>
                      </span>
                    </Link>
                  ) : (
                    <Link key={`b${a.id}`} to={`/vendors/${a.id}/bank-change`} className="alert alert--warn">
                      <span className="alert__icon"><LockIcon size={16} /></span>
                      <span className="alert__text">
                        <span className="alert__title">{t('alerts.bankTitle')}</span>
                        <span className="muted small">{t('alerts.bankBody', { vendor: a.title })}</span>
                      </span>
                    </Link>
                  ),
                )}
              </div>
            )}
          </Card>
        </div>
      </div>
    </main>
  )
}
