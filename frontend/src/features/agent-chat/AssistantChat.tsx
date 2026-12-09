// The assistant conversation, used by the docked panel (every page) and the full /assistant page.
// It reads and prepares only: a proposed payment is a draft the user sends for approval; it never approves or pays.
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { proposePayment } from '../../api/client'
import type { ProposalOut } from '../../api/types'
import { useAuth } from '../../app/auth'
import { formatMoney, useLanguage, useT } from '../../app/i18n'
import { AssistantAvatar } from '../../shared/brand'
import { formatNumber, vendorName } from '../../shared/format'
import { AlertIcon, FileIcon, SendIcon, XIcon } from '../../shared/icons'
import { ErrorBanner, Ltr, Notice, RiskBadge } from '../../shared/ui'
import { useAction } from '../../shared/useAsync'
import { answerWithoutAlertBlock, type ChatResponse, type InvoiceAlert, type ProposedAction } from './chatApi'
import { useChatSession } from './chatSession'
import { RichText, useCodeLabel } from './RichText'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

/** One flagged invoice: number, vendor in the user's language, level, and its reasons in words. */
function AlertRow({ alert }: { alert: InvoiceAlert }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const label = useCodeLabel()
  // The agent's generic sentence names the code in brackets; the app's own words read better there.
  const reasonText = (r: InvoiceAlert['reasons'][number]) => (r.text.includes(`(${r.code})`) ? label(r.code) ?? r.text : r.text)
  return (
    <li className="alert-row">
      <div className="alert-row__head">
        <span className="alert-row__title">
          <Ltr>{alert.invoice_number ?? alert.invoice_id}</Ltr>
          {alert.vendor && <> · <bdi>{vendorName(alert.vendor, lang)}</bdi></>}
        </span>
        {alert.level && <RiskBadge level={alert.level} />}
        {alert.score !== null && <span className="muted small mono">{t('alert.score', { score: alert.score })}</span>}
      </div>
      <ul className="alert-row__reasons">
        {alert.reasons.map((r) => <li key={r.code}>{reasonText(r)}</li>)}
      </ul>
    </li>
  )
}

function Alerts({ alerts }: { alerts: InvoiceAlert[] }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  return (
    <details className="alerts-box">
      <summary>
        <AlertIcon size={15} />
        {t('alerts.summary', { n: formatNumber(alerts.length, lang) })}
      </summary>
      <ul className="alerts-box__list">
        {alerts.map((a) => <AlertRow key={a.invoice_id} alert={a} />)}
      </ul>
    </details>
  )
}

/** "Send for approval": the draft goes to POST /payments/propose; the gateway decides. "Dismiss" only hides it here. */
function Proposal({ action }: { action: ProposedAction }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const [result, setResult] = useState<ProposalOut | null>(null)
  const [dismissed, setDismissed] = useState(false)
  const send = useAction(async () => {
    const res = await proposePayment(action.params, action.rationale)
    setResult(res)
    return res
  })
  const canSend = auth.can('admin', 'accountant')
  const pr = result?.payment_request
  if (dismissed) return null
  return (
    <div className="draft">
      <div className="draft__head">
        <AssistantAvatar size={18} />
        {t('proposal.title')}
      </div>
      <div className="draft__body">
        <p>
          {t('proposal.text', { invoice: action.params.invoice_id })}{' '}
          <strong className="num">{formatMoney(Number(action.params.amount), lang, action.params.currency)}</strong>
        </p>
        {pr ? (
          <Notice>
            {t('proposal.sent')}{' '}
            <Link className="link" to={`/payments/${pr.request.id}`}>
              <Ltr>PR-{String(pr.request.id).padStart(4, '0')}</Ltr>
            </Link>
          </Notice>
        ) : canSend ? (
          <div className="actions">
            <button type="button" className="btn btn--dark btn--small" onClick={() => void send.call()} disabled={send.busy}>
              {send.busy ? t('proposal.sending') : t('proposal.send')}
            </button>
            <button type="button" className="btn btn--outline btn--small" onClick={() => setDismissed(true)} disabled={send.busy}>
              {t('proposal.dismiss')}
            </button>
          </div>
        ) : (
          <p className="muted small">{t('proposal.roleCannot')}</p>
        )}
        <ErrorBanner error={send.error} onClose={send.clearError} />
      </div>
      <p className="draft__note">{t('proposal.needsApproval')}</p>
    </div>
  )
}

function Reply({ response }: { response: ChatResponse }) {
  const t = useT(messages)
  return (
    <div className="bubble-ai">
      <RichText text={answerWithoutAlertBlock(response.answer)} />
      {response.alerts.length > 0 && <Alerts alerts={response.alerts} />}
      {response.proposed_actions.map((p) => (
        <Proposal key={p.params.invoice_id} action={p} />
      ))}
      {response.sources.length > 0 && (
        <p className="sources">
          {t('sources')}
          {response.sources.map((s) => (
            <span key={s} className="src"><FileIcon size={12} />{t(`tool.${s}`, { defaultValue: s })}</span>
          ))}
        </p>
      )}
    </div>
  )
}

const SUGGESTIONS: Record<string, string[]> = {
  admin: ['suggest.flagged', 'suggest.bankChanges', 'suggest.monthSummary'],
  approver: ['suggest.riskiest', 'suggest.whyRisk', 'suggest.monthSummary'],
  accountant: ['suggest.readyToPay', 'suggest.flagged', 'suggest.policy'],
  viewer: ['suggest.monthSummary', 'suggest.policy'],
}

export function AssistantChat({ variant, onClose, autoFocus = false }: { variant: 'dock' | 'page'; onClose?: () => void; autoFocus?: boolean }) {
  const t = useT(messages)
  const auth = useAuth()
  const { entries, busy, ask } = useChatSession()
  const [draft, setDraft] = useState('')
  const bodyRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const inputId = `chat-input-${variant}`
  const role = auth.status === 'signed-in' ? auth.user.role : 'viewer'

  useEffect(() => {
    const body = bodyRef.current
    if (body) body.scrollTop = body.scrollHeight
  }, [entries])
  useEffect(() => {
    if (autoFocus) inputRef.current?.focus()
  }, [autoFocus])

  function submit(e: FormEvent) {
    e.preventDefault()
    const question = draft
    setDraft('')
    void ask(question)
  }

  return (
    <section className={`chat chat--${variant}`} aria-label={t('brand')}>
      <div className="chat__head">
        <AssistantAvatar />
        <div style={{ flex: 1 }}>
          <h2>{t('brand')}</h2>
          <p>{t('tagline')}</p>
        </div>
        {variant === 'dock' && (
          <>
            <Link to="/assistant" className="btn btn--ghost btn--small">{t('openFull')}</Link>
            {onClose && (
              <button type="button" className="icon-btn" onClick={onClose} aria-label={t('close')}>
                <XIcon />
              </button>
            )}
          </>
        )}
      </div>

      <div className="chat__body" ref={bodyRef} aria-live="polite">
        {entries.length === 0 && (
          <>
            <p className="chat__intro">{t('empty')}</p>
            <div className="chat__suggest">
              {(SUGGESTIONS[role] ?? SUGGESTIONS.viewer).map((key) => (
                <button key={key} type="button" onClick={() => void ask(t(key))} disabled={busy}>
                  {t(key)}
                </button>
              ))}
            </div>
          </>
        )}
        {entries.map((x, i) => (
          <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <p className="bubble-user" dir="auto">{x.question}</p>
            {x.response && <Reply response={x.response} />}
            {!x.response && !x.error && (
              <p className="thinking" role="status">
                <i /><i /><i /> <span className="visually-hidden">{t('thinking')}</span>
              </p>
            )}
            {x.error && (
              <div className="banner banner--danger" role="alert">
                <span>{t('error')}</span>
                <button type="button" className="btn btn--outline btn--small" onClick={() => void ask(x.question)} disabled={busy}>
                  {t('retry')}
                </button>
                <span className="visually-hidden">{x.error}</span>
              </div>
            )}
          </div>
        ))}
      </div>

      <form className="chat__form" onSubmit={submit}>
        <div className="chat__box">
          <label htmlFor={inputId} className="visually-hidden">{t('inputLabel')}</label>
          <input
            id={inputId}
            ref={inputRef}
            dir="auto"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={t('placeholder')}
            maxLength={4000}
            disabled={busy}
          />
          <button type="submit" className="chat__send" aria-label={t('send')} disabled={busy || !draft.trim() || auth.status !== 'signed-in'}>
            <SendIcon size={16} weight="bold" />
          </button>
        </div>
        <small className="chat__hint">{t('readOnly')}</small>
      </form>
    </section>
  )
}
