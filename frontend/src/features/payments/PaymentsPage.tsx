// Owner: Karim. All payment requests, and the bank file (GET /payments/export.csv).
import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { downloadPaymentsCsv, listPaymentRequests } from '../../api/client'
import type { PaymentRow } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useT } from '../../app/i18n'
import { displayId, formatAmount, formatDate, vendorName } from '../../shared/format'
import { DownloadIcon } from '../../shared/icons'
import { ApprovalBadge, Card, Empty, ErrorBanner, LoadError, Loading, Ltr, Notice, PageHeader, RiskBadge, StatusBadge, Tabs } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
type Filter = 'all' | 'PENDING_APPROVAL' | 'PAID_SIMULATED' | 'REJECTED'

export function PaymentsTable({ rows }: { rows: PaymentRow[] }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const navigate = useNavigate()
  return (
    <div className="table-wrap">
      <table className="table table--hover">
        <thead>
          <tr>
            <th scope="col">{t('list.ref')}</th>
            <th scope="col">{t('list.vendor')}</th>
            <th scope="col">{t('list.amount')}</th>
            <th scope="col">{t('list.requestedBy')}</th>
            <th scope="col">{t('list.risk')}</th>
            <th scope="col">{t('list.approvals')}</th>
            <th scope="col">{t('list.status')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.request.id} className="row-link" onClick={() => navigate(`/payments/${r.request.id}`)}>
              <td>
                <Link to={`/payments/${r.request.id}`} className="link" onClick={(e) => e.stopPropagation()}>
                  <Ltr>{displayId('PR', r.request.id)}</Ltr>
                </Link>
                <div className="muted small">{formatDate(r.request.paid_at ?? r.request.created_at, lang)}</div>
              </td>
              <td>
                <bdi title={r.vendor.name}>{vendorName(r.vendor.name, lang)}</bdi>
              </td>
              <td className="num">
                <strong>{formatAmount(r.request.amount, r.request.currency, lang)}</strong>
              </td>
              <td className="muted">{r.created_by.full_name}</td>
              <td>{r.risk ? <RiskBadge level={r.risk.level} /> : <span className="muted">—</span>}</td>
              <td>
                {r.request.status === 'PENDING_APPROVAL' ? (
                  <span className="num">
                    {r.approval.approvals_received}/{r.approval.approvals_required} <ApprovalBadge status={r.approval.status} />
                  </span>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
              <td>
                <StatusBadge status={r.request.status} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function PaymentsPage() {
  const t = useT(messages)
  const auth = useAuth()
  const [filter, setFilter] = useState<Filter>('all')
  const [downloaded, setDownloaded] = useState<string | null>(null)
  const state = useAsync(() => listPaymentRequests(), [])
  const exportCsv = useAction(async (status: 'paid' | 'approved') => {
    const name = await downloadPaymentsCsv(status)
    setDownloaded(name)
    return name
  })
  const finance = auth.can('admin', 'accountant')

  const rows = useMemo(() => (state.status === 'ready' ? state.data.filter((r) => filter === 'all' || r.request.status === filter) : []), [state, filter])
  const count = (f: Filter) => (state.status === 'ready' ? state.data.filter((r) => f === 'all' || r.request.status === f).length : undefined)

  return (
    <main className="page">
      <PageHeader title={t('list.title')} subtitle={t('list.subtitle')}>
        {finance && (
          <>
            <button type="button" className="btn btn--primary" onClick={() => void exportCsv.call('paid')} disabled={exportCsv.busy}>
              <DownloadIcon size={16} /> {t('export.paid')}
            </button>
            <button type="button" className="btn btn--outline" onClick={() => void exportCsv.call('approved')} disabled={exportCsv.busy}>
              <DownloadIcon size={16} /> {t('export.approved')}
            </button>
          </>
        )}
      </PageHeader>
      <ErrorBanner error={exportCsv.error} onClose={exportCsv.clearError} />
      {downloaded && <Notice>{t('export.done', { name: downloaded })}</Notice>}

      <Card className="card--flush">
        <div className="toolbar">
          <Tabs
            label={t('list.filter')}
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'all', label: t('list.tabs.all'), count: count('all') },
              { value: 'PENDING_APPROVAL', label: t('list.tabs.pending'), count: count('PENDING_APPROVAL') },
              { value: 'PAID_SIMULATED', label: t('list.tabs.paid'), count: count('PAID_SIMULATED') },
              { value: 'REJECTED', label: t('list.tabs.rejected'), count: count('REJECTED') },
            ]}
          />
        </div>
        {state.status === 'loading' && <Loading />}
        {state.status === 'error' && <LoadError error={state.error} />}
        {state.status === 'ready' && rows.length === 0 && <Empty title={t('list.empty')} />}
        {rows.length > 0 && <PaymentsTable rows={rows} />}
      </Card>
    </main>
  )
}
