// Owner: Karim (Beta). Plan & billing: the company's plan, this month's usage against its limits, and the plans.
import { chooseBillingPlan, getBilling } from '../../api/client'
import type { BillingPlan } from '../../api/types'
import { useLanguage, useT } from '../../app/i18n'
import { formatDate, formatNumber } from '../../shared/format'
import { Badge, Card, ErrorBanner, LoadError, Loading, Notice, PageHeader } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

function Meter({ label, used, limit }: { label: string; used: number; limit: number | null }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const share = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0
  const tone = limit && share >= 90 ? 'usage__bar--danger' : limit && share >= 70 ? 'usage__bar--warn' : ''
  return (
    <div className="usage">
      <div className="usage__label">
        <span>{label}</span>
        <span className="muted">
          {formatNumber(used, lang)} / {limit === null ? t('unlimited') : formatNumber(limit, lang)}
        </span>
      </div>
      {limit !== null && (
        <div className="usage__track" role="progressbar" aria-valuenow={share} aria-valuemin={0} aria-valuemax={100} aria-label={label}>
          <div className={`usage__bar ${tone}`} style={{ width: `${share}%` }} />
        </div>
      )}
    </div>
  )
}

function price(plan: BillingPlan, t: ReturnType<typeof useT>, lang: string) {
  if (plan.price_egp === null) return t('onRequest')
  return t('perMonth', { amount: formatNumber(Number(plan.price_egp), lang) })
}

export function BillingPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const state = useAsync(() => getBilling(), [])
  const choose = useAction(async (plan: string) => {
    await chooseBillingPlan(plan)
    state.reload()
  })

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const b = state.data

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')} />
      {b.status === 'expired' && <Notice tone="warn">{t('expired')}</Notice>}
      <Card
        title={
          <>
            {t(`plan.${b.plan.key}`)} <Badge tone={b.status === 'active' ? 'ok' : b.status === 'trialing' ? 'info' : 'warn'}>{t(`status.${b.status}`)}</Badge>
          </>
        }
      >
        <p className="muted">
          {b.status === 'trialing' ? t('trialEnds', { date: formatDate(b.period_end, lang) }) : t('periodEnds', { date: formatDate(b.period_end, lang) })}
        </p>
        <div className="grid-auto">
          <Meter label={t('usage.users')} used={b.usage.users} limit={b.plan.users} />
          <Meter label={t('usage.invoices')} used={b.usage.invoices_this_month} limit={b.plan.invoices_per_month} />
        </div>
      </Card>

      <div className="grid-3">
        {b.plans.map((p) => {
          const current = p.key === b.plan.key
          return (
            <Card key={p.key} title={t(`plan.${p.key}`)} tone={current ? 'accent' : undefined}>
              <p className="plan__price">{price(p, t, lang)}</p>
              <ul className="plan__list">
                <li>{p.users === null ? t('feature.usersAny') : t('feature.users', { n: formatNumber(p.users, lang) })}</li>
                <li>{p.invoices_per_month === null ? t('feature.invoicesAny') : t('feature.invoices', { n: formatNumber(p.invoices_per_month, lang) })}</li>
                <li>{t('feature.controls')}</li>
                <li>{t('feature.assistant')}</li>
              </ul>
              <button type="button" className={`btn ${current ? '' : 'btn--primary'}`} disabled={current || choose.busy} onClick={() => void choose.call(p.key)}>
                {current ? t('current') : t('choose')}
              </button>
            </Card>
          )
        })}
      </div>
      <ErrorBanner error={choose.error} onClose={choose.clearError} />
      <p className="muted small">{t('paymentNote')}</p>
    </main>
  )
}
