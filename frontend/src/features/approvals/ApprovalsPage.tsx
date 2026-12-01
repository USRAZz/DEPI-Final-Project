// Approvals queue: payment requests waiting for a signature. The creator's own requests are listed apart, since
// maker-checker forbids approving them.
import { listPaymentRequests } from '../../api/client'
import { useAuth } from '../../app/auth'
import { useT } from '../../app/i18n'
import { Card, Empty, LoadError, Loading, PageHeader } from '../../shared/ui'
import { useAsync } from '../../shared/useAsync'
import { PaymentsTable } from '../payments/PaymentsPage'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

export function ApprovalsPage() {
  const t = useT(messages)
  const auth = useAuth()
  const state = useAsync(() => listPaymentRequests('PENDING_APPROVAL'), [])
  if (auth.status !== 'signed-in') return null
  const me = auth.user

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const waiting = state.data.filter((r) => r.approval.status === 'PENDING_APPROVAL' && r.request.creator_id !== me.id)
  const ready = state.data.filter((r) => r.approval.status === 'APPROVED')
  const mine = state.data.filter((r) => r.approval.status === 'PENDING_APPROVAL' && r.request.creator_id === me.id)

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')} />
      <Card title={t('waiting', { n: waiting.length })} className="card--flush">
        {waiting.length ? <PaymentsTable rows={waiting} /> : <Empty title={t('none')} />}
      </Card>
      {ready.length > 0 && (
        <Card title={t('ready', { n: ready.length })} className="card--flush">
          <PaymentsTable rows={ready} />
        </Card>
      )}
      {mine.length > 0 && (
        <Card title={t('mine', { n: mine.length })} className="card--flush">
          <p className="muted small card__note">{t('mineNote')}</p>
          <PaymentsTable rows={mine} />
        </Card>
      )}
    </main>
  )
}
