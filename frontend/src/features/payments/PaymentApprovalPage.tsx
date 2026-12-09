import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { decidePaymentRequest, executePaymentRequest, getPaymentRequest } from '../../api/client'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { displayId, formatAmount, formatDateTime, formatNumber, maskIban, vendorName } from '../../shared/format'
import { ApprovalBadge, ApprovalChain, Card, ErrorBanner, LoadError, Loading, Ltr, Notice, RiskBadge, StatusBadge } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

export function PaymentApprovalPage() {
  const { requestId = '' } = useParams()
  const t = useT(messages)
  const shared = useShellT()
  const { lang } = useLanguage()
  const auth = useAuth()
  const state = useAsync(() => getPaymentRequest(Number(requestId)), [requestId])
  const [outcome, setOutcome] = useState<'approved' | 'rejected' | 'paid' | null>(null)
  const [comment, setComment] = useState('')

  const decide = useAction(async (approved: boolean) => {
    await decidePaymentRequest(Number(requestId), approved, comment)
    setOutcome(approved ? 'approved' : 'rejected')
    state.reload()
  })
  const execute = useAction(async () => {
    await executePaymentRequest(Number(requestId))
    setOutcome('paid')
    state.reload()
  })

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  if (auth.status !== 'signed-in') return null
  const me = auth.user
  const { request, vendor, account, created_by: createdBy, risk, approval, approvals } = state.data
  const amount = formatAmount(request.amount, request.currency, lang)
  const pending = request.status === 'PENDING_APPROVAL'
  // Maker-checker: whoever created the request cannot approve it. The gateway enforces this too; the screen only
  // avoids offering a button that would be refused.
  const isCreator = request.creator_id === me.id
  const alreadyDecided = approvals.some((a) => a.approver.id === me.id)
  const approverRole = me.role === 'admin' || me.role === 'approver'
  const canApprove = pending && approverRole && !isCreator && !alreadyDecided && approval.status === 'PENDING_APPROVAL'
  const canExecute = pending && (me.role === 'admin' || me.role === 'accountant') && approval.status === 'APPROVED'
  const required = approval.approvals_required
  const received = approvals.filter((a) => a.approved).length

  return (
    <main className="page">
      <div className="page__head">
        <h1 className="page__title">
          {t('title')} <Ltr>{displayId('PR', request.id)}</Ltr>
          <StatusBadge status={request.status} />
        </h1>
        <Link to="/payments" className="link small">
          {t('back')}
        </Link>
      </div>

      <div className="row">
        <div className="col-wide">
          <Card>
            <div className="card__head" style={{ alignItems: 'flex-end' }}>
              <div>
                <span className="muted">{t('payTo')}</span>
                <div className="vendor-name"><bdi title={vendor.name}>{vendorName(vendor.name, lang)}</bdi></div>
              </div>
              <span className="amount-lg">{amount}</span>
            </div>
            <dl className="facts">
              <div>
                <dt>{t('facts.invoices')}</dt>
                <dd>
                  <Link to={`/invoices/${request.invoice_id}`} className="link">
                    <Ltr>{displayId('INV', request.invoice_id)}</Ltr>
                  </Link>
                </dd>
              </div>
              <div>
                <dt>{t('facts.requestedBy')}</dt>
                <dd>{createdBy.full_name}</dd>
              </div>
              <div>
                <dt>{t('facts.bank')}</dt>
                <dd>{shared(`banks.${account.bank_name}`, { defaultValue: account.bank_name })}</dd>
              </div>
              <div>
                <dt>{t('facts.account')}</dt>
                <dd>
                  {t(`accountStatus.${account.status}`)} · {t('facts.timesPaid', { n: formatNumber(account.times_paid, lang) })}
                </dd>
              </div>
              <div>
                <dt>{t('facts.created')}</dt>
                <dd>{formatDateTime(request.created_at, lang)}</dd>
              </div>
              {request.paid_at && (
                <div>
                  <dt>{t('facts.paidAt')}</dt>
                  <dd>{formatDateTime(request.paid_at, lang)}</dd>
                </div>
              )}
            </dl>
            {request.note && <p className="muted small" dir="auto">{request.note}</p>}
          </Card>

          {risk && (
            <Card
              title={t('risk.title')}
              actions={
                <span>
                  <RiskBadge level={risk.level} />{' '}
                  <span className="num">
                    {formatNumber(risk.score, lang)} / {formatNumber(100, lang)}
                  </span>
                </span>
              }
            >
              <div className="meter" role="img" aria-label={`${risk.score} / 100`}>
                <div className={`meter__fill meter__fill--${risk.level}`} style={{ width: `${risk.score}%` }} />
              </div>
              {risk.shap_reasons.length > 0 ? (
                <ul className="plain-list">
                  {risk.shap_reasons.map((r) => (
                    <li key={r.feature} className="reason">
                      <span>{t(`risk.reasons.${r.feature}`, { defaultValue: shared(`issue.${r.feature}`, { defaultValue: r.feature }) })}</span>
                      <span className="muted">
                        <Ltr>+{formatNumber(r.contribution, lang)}</Ltr>
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted small">{t('risk.noReasons')}</p>
              )}
            </Card>
          )}
        </div>

        <div className="col-narrow">
          <Card tone={approval.status === 'REJECTED' ? 'danger' : approval.status === 'APPROVED' ? 'accent' : 'warn'}>
            <span className="small eyebrow">{t('gateway.title')}</span>
            <strong style={{ fontSize: 18 }}>
              <ApprovalBadge status={approval.status} />
            </strong>
            {approval.reasons.length > 0 && (
              <ul className="plain-list small" style={{ gap: 4 }}>
                {approval.reasons.map((code) => (
                  <li key={code} dir="auto">{t(`gateway.reasons.${code}`, { defaultValue: code })}</li>
                ))}
              </ul>
            )}
          </Card>

          <Card title={t('chain.title', { n: formatNumber(required, lang) })}>
            <ApprovalChain
              received={received}
              required={required}
              status={approval.status}
              myTurn={canApprove}
              paid={request.status === 'PAID_SIMULATED'}
            />
            <ol className="plain-list" style={{ gap: 10 }}>
              <li className="step">
                <span className="step__dot" aria-hidden="true">·</span>
                <span>
                  <strong>{createdBy.full_name}</strong>
                  <br />
                  <span className="muted small">{t('chain.creator')}</span>
                </span>
              </li>
              {approvals.map((a) => (
                <li key={a.approver.id} className="step">
                  <span className={`step__dot ${a.approved ? 'step__dot--done' : 'step__dot--no'}`} aria-hidden="true">
                    {a.approved ? '✓' : '✕'}
                  </span>
                  <span>
                    <strong>{a.approver.full_name}</strong>
                    <br />
                    <span className="muted small">{t(a.approved ? 'chain.approvedAt' : 'chain.rejectedAt', { at: formatDateTime(a.at, lang) })}</span>
                  </span>
                </li>
              ))}
              {pending && received < required && approval.status === 'PENDING_APPROVAL' && (
                <li className="step">
                  <span className="step__dot step__dot--waiting" aria-hidden="true">
                    {formatNumber(received + 1, lang)}
                  </span>
                  <span>
                    <strong>{canApprove ? t('chain.you') : t('chain.next')}</strong>
                    <br />
                    <span className="muted small">{t('chain.waiting')}</span>
                  </span>
                </li>
              )}
            </ol>
          </Card>

          {pending && (
            <Card tone="accent" title={canExecute ? t('execute.title') : t('sign.title')}>
              <div className="signed">
                <span>
                  <strong>{t('sign.amount')}</strong> <span className="num">{amount}</span>
                </span>
                <span>
                  <strong>{t('sign.account')}</strong> <Ltr>{maskIban(account.iban)}</Ltr>
                </span>
              </div>
              {canExecute ? (
                <>
                  <p className="muted small">{t('execute.note')}</p>
                  <button type="button" className="btn btn--primary" disabled={execute.busy} onClick={() => void execute.call()}>
                    {execute.busy ? t('execute.running') : t('execute.button')}
                  </button>
                </>
              ) : (
                <>
                  <p className="muted small">{t('sign.note')}</p>
                  {canApprove && (
                    <div className="field">
                      <label htmlFor="comment">{t('sign.comment')}</label>
                      <input id="comment" dir="auto" maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)} />
                    </div>
                  )}
                  <div className="actions">
                    <button type="button" className="btn btn--primary" disabled={!canApprove || decide.busy} onClick={() => void decide.call(true)}>
                      {t('sign.approve')}
                    </button>
                    <button type="button" className="btn btn--danger" disabled={!canApprove || decide.busy} onClick={() => void decide.call(false)}>
                      {t('sign.reject')}
                    </button>
                  </div>
                  {isCreator && <p className="small text-warn">{t('sign.creatorCannotApprove')}</p>}
                  {!approverRole && <p className="small muted">{t('sign.roleCannotApprove')}</p>}
                  {alreadyDecided && !isCreator && <p className="small muted">{t('sign.alreadyDecided')}</p>}
                </>
              )}
            </Card>
          )}
          {outcome && <Notice>{t(`sign.${outcome}`)}</Notice>}
          <ErrorBanner error={decide.error ?? execute.error} onClose={() => (decide.clearError(), execute.clearError())} />
        </div>
      </div>
    </main>
  )
}
