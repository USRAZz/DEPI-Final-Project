import { useEffect, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { confirmBankChange, getBankChange, rejectBankChange, requestBankChange } from '../../api/client'
import type { AccountView } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { formatNumber, maskIban, vendorName } from '../../shared/format'
import { Badge, Card, ErrorBanner, LoadError, Loading, Ltr, Notice } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

const CHECKS = ['calledKnownNumber', 'voiceConfirmed', 'bankLetter'] as const
const HOLD_HOURS = 48

function useNow(intervalMs: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(id)
  }, [intervalMs])
  return now
}

function RequestChange({ vendorId, onDone }: { vendorId: number; onDone: () => void }) {
  const t = useT(messages)
  const [form, setForm] = useState({ bank_name: '', iban: '', reason: '' })
  const send = useAction(async () => {
    await requestBankChange(vendorId, form)
    onDone()
  })
  return (
    <Card title={t('request.title')}>
      <form
        className="grid-2"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          void send.call()
        }}
      >
        <div className="field">
          <label htmlFor="rc-bank">{t('new.bank')}</label>
          <input id="rc-bank" required minLength={2} value={form.bank_name} onChange={(e) => setForm({ ...form, bank_name: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="rc-iban">{t('new.iban')}</label>
          <input id="rc-iban" required dir="ltr" value={form.iban} onChange={(e) => setForm({ ...form, iban: e.target.value })} />
        </div>
        <div className="field grid-full">
          <label htmlFor="rc-reason">{t('request.reason')}</label>
          <input id="rc-reason" dir="auto" maxLength={500} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
        </div>
        <p className="muted small grid-full">{t('request.note', { n: HOLD_HOURS })}</p>
        <ErrorBanner error={send.error} onClose={send.clearError} />
        <div className="actions grid-full">
          <button type="submit" className="btn btn--primary" disabled={send.busy}>
            {t('request.submit')}
          </button>
        </div>
      </form>
    </Card>
  )
}

export function BankChangePage() {
  const { vendorId = '' } = useParams()
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const state = useAsync(() => getBankChange(Number(vendorId)), [vendorId])
  const now = useNow(30_000)
  const [done, setDone] = useState<Record<string, boolean>>({})
  const [outcome, setOutcome] = useState<'confirmed' | 'rejected' | 'requested' | null>(null)
  const confirm = useAction(async () => {
    await confirmBankChange(Number(vendorId), done)
    setOutcome('confirmed')
    setDone({})
    state.reload()
  })
  const reject = useAction(async () => {
    await rejectBankChange(Number(vendorId))
    setOutcome('rejected')
    state.reload()
  })

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  if (auth.status !== 'signed-in') return null
  const { vendor, current, proposed, requested_by: requestedBy } = state.data
  const approver = auth.can('admin', 'approver')
  const finance = auth.can('admin', 'accountant')
  const isRequester = requestedBy?.id === auth.user.id

  const header = (
    <div className="page__head">
      <h1 className="page__title">
        {t('title')} · <bdi title={vendor.name}>{vendorName(vendor.name, lang)}</bdi> {proposed && <Badge tone="warn">{t('onHold')}</Badge>}
      </h1>
      <Link to="/vendors" className="link small">
        {t('back')}
      </Link>
    </div>
  )

  if (!proposed) {
    return (
      <main className="page">
        {header}
        {outcome && <Notice>{t(`outcome.${outcome}`)}</Notice>}
        {current ? (
          <div className="grid-auto" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))' }}>
            <AccountCard account={current} label={t('current')} note={t('currentNote', { n: formatNumber(current.times_paid, lang) })} />
          </div>
        ) : (
          <p className="muted">{t('noAccount')}</p>
        )}
        <p className="muted">{t('noRequest')}</p>
        {finance && (
          <RequestChange
            vendorId={vendor.id}
            onDone={() => {
              setOutcome('requested')
              state.reload()
            }}
          />
        )}
      </main>
    )
  }

  const msLeft = proposed.hold_until ? Math.max(0, Date.parse(proposed.hold_until) - now) : 0
  const minutesLeft = Math.ceil(msLeft / 60_000)
  const hh = formatNumber(Math.floor(minutesLeft / 60), lang)
  const mm = new Intl.NumberFormat(lang === 'ar' ? 'ar-EG' : 'en-US', { minimumIntegerDigits: 2 }).format(minutesLeft % 60)
  const allChecked = CHECKS.every((c) => done[c])
  const canConfirm = approver && !isRequester && allChecked && msLeft === 0

  return (
    <main className="page">
      {header}

      <Card>
        <div className="card__head">
          <div>
            <span className="muted">{t('vendor')}</span>
            <div className="vendor-name"><bdi title={vendor.name}>{vendorName(vendor.name, lang)}</bdi></div>
            <span className="muted small">{t('requestedBy', { name: requestedBy?.full_name ?? '—' })}</span>
          </div>
          <div className="hold" role="timer" aria-live="off">
            <span className="small" style={{ fontWeight: 700, color: 'var(--warn)' }}>{msLeft > 0 ? t('holdEndsIn') : t('holdEnded')}</span>
            <span className="hold__time"><bdi dir="ltr">{hh}:{mm}</bdi></span>
            <span className="muted small">{t('holdOf', { n: formatNumber(HOLD_HOURS, lang) })}</span>
          </div>
        </div>
      </Card>

      <div className="grid-auto" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))' }}>
        {current && <AccountCard account={current} label={t('current')} note={t('currentNote', { n: formatNumber(current.times_paid, lang) })} />}
        <AccountCard account={proposed} label={t('proposed')} note={t('proposedNote')} highlight />
      </div>

      <Card title={t('checks.title')}>
        {CHECKS.map((c) => (
          <div key={c} className="check">
            <input type="checkbox" id={c} checked={!!done[c]} onChange={(e) => setDone({ ...done, [c]: e.target.checked })} disabled={!approver || isRequester} />
            <label htmlFor={c}>
              <strong>{t(`checks.${c}.title`)}</strong>
              <span className="muted small">{t(`checks.${c}.hint`)}</span>
            </label>
          </div>
        ))}
        {outcome && <Notice>{t(`outcome.${outcome}`)}</Notice>}
        <ErrorBanner error={confirm.error ?? reject.error} onClose={() => (confirm.clearError(), reject.clearError())} />
        {approver ? (
          <div className="actions">
            <button type="button" className="btn btn--primary" disabled={!canConfirm || confirm.busy} onClick={() => void confirm.call()}>
              {t('confirm')}
            </button>
            <button type="button" className="btn btn--danger" disabled={reject.busy} onClick={() => void reject.call()}>
              {t('reject')}
            </button>
            {!canConfirm && <span className="muted small">{isRequester ? t('secondPerson') : t('confirmLocked')}</span>}
          </div>
        ) : (
          <p className="muted small">{t('approverOnly')}</p>
        )}
      </Card>
    </main>
  )
}

function AccountCard({ account, label, note, highlight }: { account: AccountView; label: string; note: string; highlight?: boolean }) {
  const t = useShellT()
  return (
    <section className={`card${highlight ? ' card--hold' : ''}`}>
      <span className="small" style={{ fontWeight: 700, color: highlight ? 'var(--warn)' : 'var(--muted)' }}>{label}</span>
      <strong>{t(`banks.${account.bank_name}`, { defaultValue: account.bank_name })}</strong>
      <span className="iban"><Ltr>{maskIban(account.iban)}</Ltr></span>
      <span className="small" style={{ fontWeight: 600, color: highlight ? 'var(--warn)' : 'var(--brand)' }}>{note}</span>
    </section>
  )
}
