// Owner: Anan. How the controls are doing: decisions by type, the audit chain, recent blocks (GET /security/summary).
import { getSecuritySummary } from '../../api/client'
import { useLanguage, useT } from '../../app/i18n'
import { formatDateTime, formatNumber } from '../../shared/format'
import { AlertIcon, CheckIcon, LockIcon, ShieldIcon } from '../../shared/icons'
import { Card, Empty, LoadError, Loading, Ltr, PageHeader } from '../../shared/ui'
import { useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
const CONTROLS = ['gateway', 'makerChecker', 'hmac', 'hold', 'quarantine', 'injection', 'audit', 'tenant'] as const

export function SecurityPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const state = useAsync(getSecuritySummary, [])

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const s = state.data
  const n = (v: number | undefined) => formatNumber(v ?? 0, lang)

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')} />
      <div className="grid-auto">
        <Card className="kpi">
          <div className="kpi__top">
            <span className="kpi__label">{t('kpi.chain')}</span>
            <span className={`kpi__icon${s.chain_ok ? '' : ' kpi__icon--danger'}`}>{s.chain_ok ? <CheckIcon /> : <AlertIcon />}</span>
          </div>
          <span className="kpi__value">{s.chain_ok ? t('kpi.intact') : t('kpi.broken')}</span>
          <div className="kpi__foot muted">{t('kpi.entries', { n: n(s.total) })}</div>
        </Card>
        <Card className="kpi">
          <div className="kpi__top">
            <span className="kpi__label">{t('kpi.blocked')}</span>
            <span className="kpi__icon kpi__icon--danger"><LockIcon /></span>
          </div>
          <span className="kpi__value">{n(s.decisions.BLOCK)}</span>
          <div className="kpi__foot muted">{t('kpi.blockedNote')}</div>
        </Card>
        <Card className="kpi">
          <div className="kpi__top">
            <span className="kpi__label">{t('kpi.held')}</span>
            <span className="kpi__icon kpi__icon--warn"><ShieldIcon /></span>
          </div>
          <span className="kpi__value">{n(s.decisions.PENDING_APPROVAL)}</span>
          <div className="kpi__foot muted">{t('kpi.heldNote')}</div>
        </Card>
        <Card className="kpi">
          <div className="kpi__top">
            <span className="kpi__label">{t('kpi.allowed')}</span>
            <span className="kpi__icon"><CheckIcon /></span>
          </div>
          <span className="kpi__value">{n((s.decisions.ALLOW ?? 0) + (s.decisions.APPROVED ?? 0))}</span>
          <div className="kpi__foot muted">{t('kpi.allowedNote')}</div>
        </Card>
      </div>

      <div className="row">
        <div className="col-wide">
          <Card title={t('blocks.title')} className="card--flush">
            {s.recent_blocks.length === 0 ? (
              <Empty title={t('blocks.none')} />
            ) : (
              <div className="alert-list">
                {s.recent_blocks.map((b) => (
                  <div key={b.id} className="alert alert--danger">
                    <span className="alert__icon"><AlertIcon size={16} /></span>
                    <span className="alert__text">
                      <span className="alert__title">
                        {t(`action.${b.action}`, { defaultValue: b.action })} · <span className="muted small">{formatDateTime(b.timestamp, lang)}</span>
                      </span>
                      <span className="small" dir="auto">{b.result}</span>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Card>
          <Card title={t('actions.title')}>
            <ul className="plain-list">
              {Object.entries(s.actions).sort((a, b) => b[1] - a[1]).map(([a, count]) => (
                <li key={a} className="reason">
                  <span>{t(`action.${a}`, { defaultValue: a })}</span>
                  <span className="num">{n(count)}</span>
                </li>
              ))}
            </ul>
            {s.head_hash && (
              <p className="muted small">
                {t('head')} <Ltr>{s.head_hash.slice(0, 24)}…</Ltr>
              </p>
            )}
          </Card>
        </div>
        <div className="col-narrow">
          <Card title={t('controls.title')}>
            <ul className="plain-list controls">
              {CONTROLS.map((c) => (
                <li key={c} className="control">
                  <span className="control__dot" aria-hidden="true">
                    <CheckIcon size={14} />
                  </span>
                  <span>
                    <strong>{t(`controls.${c}.title`)}</strong>
                    <br />
                    <span className="muted small">{t(`controls.${c}.body`)}</span>
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </main>
  )
}
