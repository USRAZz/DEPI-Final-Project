// Owners: Karim + Yousra (Beta). Expense reimbursement: my payee account, a receipt photo, my claims.
// The receipt is read like any invoice and paid back through the usual payment request, gateway and approvals.
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { getMyPayee, listClaims, setMyPayee, submitClaim } from '../../api/client'
import type { ClaimView } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useT } from '../../app/i18n'
import { displayId, formatAmount, formatDate, formatDateTime } from '../../shared/format'
import { UploadIcon } from '../../shared/icons'
import { Badge, Card, Empty, ErrorBanner, IssueList, LoadError, Loading, Ltr, Notice, PageHeader, StatusBadge, Tabs } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

function maskIban(iban: string) {
  return `${iban.slice(0, 4)} •••• ${iban.slice(-4)}`
}

function AccountCard() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const state = useAsync(() => getMyPayee(), [])
  const [bank, setBank] = useState('')
  const [iban, setIban] = useState('')
  const [editing, setEditing] = useState(false)
  const save = useAction(async () => {
    await setMyPayee(bank.trim(), iban.replace(/\s+/g, '').toUpperCase())
    setEditing(false)
    setBank('')
    setIban('')
    state.reload()
  })

  if (state.status === 'loading') return <Card title={t('account.title')}><Loading /></Card>
  if (state.status === 'error') return <Card title={t('account.title')}><LoadError error={state.error} /></Card>
  const current = state.data.account?.current ?? null
  const proposed = state.data.account?.proposed ?? null
  const showForm = editing || (!current && !proposed)

  return (
    <Card title={t('account.title')}>
      <p className="muted small">{t('account.why')}</p>
      {current && (
        <p>
          <Badge tone="ok">{t('account.verified')}</Badge> {current.bank_name} · <Ltr>{maskIban(current.iban)}</Ltr>
        </p>
      )}
      {proposed && (
        <Notice tone="warn">
          {t('account.onHold', { bank: proposed.bank_name })} <Ltr>{maskIban(proposed.iban)}</Ltr>
          {proposed.hold_until && <> · {t('account.holdUntil', { when: formatDateTime(proposed.hold_until, lang) })}</>}
        </Notice>
      )}
      {!showForm && !proposed && (
        <button type="button" className="btn" onClick={() => setEditing(true)}>
          {t('account.change')}
        </button>
      )}
      {showForm && (
        <form
          className="form"
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            void save.call()
          }}
        >
          <div className="field">
            <label htmlFor="payee-bank">{t('account.bank')}</label>
            <input id="payee-bank" required maxLength={100} value={bank} onChange={(e) => setBank(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="payee-iban">{t('account.iban')}</label>
            <input id="payee-iban" required dir="ltr" placeholder="EG.." value={iban} onChange={(e) => setIban(e.target.value)} />
          </div>
          <button type="submit" className="btn btn--primary" disabled={save.busy}>
            {t('account.save')}
          </button>
        </form>
      )}
      <ErrorBanner error={save.error} onClose={save.clearError} />
    </Card>
  )
}

function ReceiptCard({ onDone }: { onDone: (c: ClaimView) => void }) {
  const t = useT(messages)
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [note, setNote] = useState('')
  const send = useAction(async () => {
    if (!file) return null
    const view = await submitClaim(file, note.trim())
    setFile(null)
    setNote('')
    if (input.current) input.current.value = ''
    onDone(view)
    return view
  })
  return (
    <Card title={t('receipt.title')}>
      <form
        className="form"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          void send.call()
        }}
      >
        <div className="field">
          <label htmlFor="receipt-file">{t('receipt.file')}</label>
          {/* capture: on a phone this opens the camera */}
          <input id="receipt-file" ref={input} type="file" accept="image/*,.pdf" capture="environment" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <span className="muted small">{t('receipt.hint')}</span>
        </div>
        <div className="field">
          <label htmlFor="receipt-note">{t('receipt.note')}</label>
          <input id="receipt-note" maxLength={500} value={note} placeholder={t('receipt.notePlaceholder')} onChange={(e) => setNote(e.target.value)} />
        </div>
        <button type="submit" className="btn btn--primary" disabled={!file || send.busy}>
          <UploadIcon size={16} /> {send.busy ? t('receipt.reading') : t('receipt.send')}
        </button>
      </form>
      <ErrorBanner error={send.error} onClose={send.clearError} />
    </Card>
  )
}

export function ExpensesPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const seesAll = auth.can('admin', 'accountant', 'approver')
  const [scope, setScope] = useState<'mine' | 'all'>('mine')
  const [last, setLast] = useState<ClaimView | null>(null)
  const state = useAsync(() => listClaims(scope === 'mine'), [scope])

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')} />
      <div className="grid-auto">
        <ReceiptCard
          onDone={(c) => {
            setLast(c)
            state.reload()
          }}
        />
        <AccountCard />
      </div>
      {last && (
        <Notice tone={last.invoice.invoice.status === 'VALIDATED' ? 'ok' : 'warn'}>
          {t('receipt.done', { id: displayId('EXP', last.claim.id) })} <StatusBadge status={last.invoice.invoice.status} />
        </Notice>
      )}

      <Card className="card--flush">
        {seesAll && (
          <div className="toolbar">
            <Tabs
              label={t('list.scope')}
              value={scope}
              onChange={setScope}
              options={[
                { value: 'mine', label: t('list.mine') },
                { value: 'all', label: t('list.all') },
              ]}
            />
          </div>
        )}
        {state.status === 'loading' && <Loading />}
        {state.status === 'error' && <LoadError error={state.error} />}
        {state.status === 'ready' && state.data.length === 0 && <Empty title={t('list.empty')} />}
        {state.status === 'ready' && state.data.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">{t('col.claim')}</th>
                  {scope === 'all' && <th scope="col">{t('col.employee')}</th>}
                  <th scope="col">{t('col.shop')}</th>
                  <th scope="col">{t('col.date')}</th>
                  <th scope="col">{t('col.amount')}</th>
                  <th scope="col">{t('col.status')}</th>
                  <th scope="col">{t('col.payment')}</th>
                </tr>
              </thead>
              <tbody>
                {state.data.map((c) => {
                  const inv = c.invoice.invoice
                  const f = inv.fields
                  return (
                    <tr key={c.claim.id}>
                      <td>
                        {auth.can('admin', 'accountant', 'approver') && c.employee.id !== auth.user?.id ? (
                          <Link className="link" to={`/invoices/${inv.id}`}>
                            <Ltr>{displayId('EXP', c.claim.id)}</Ltr>
                          </Link>
                        ) : (
                          <Ltr>{displayId('EXP', c.claim.id)}</Ltr>
                        )}
                        {c.claim.note && <div className="muted small">{c.claim.note}</div>}
                      </td>
                      {scope === 'all' && <td>{c.employee.full_name}</td>}
                      <td>
                        <bdi>{f?.vendor ?? '—'}</bdi>
                      </td>
                      <td className="muted">{formatDate(f?.date ?? c.claim.created_at, lang)}</td>
                      <td className="num">{f ? formatAmount(f.amount, f.currency, lang) : '—'}</td>
                      <td>
                        <StatusBadge status={inv.status} />
                        <IssueList codes={inv.extraction_issues} />
                      </td>
                      <td>{c.payment_status ? <StatusBadge status={c.payment_status} /> : <span className="muted">{t('col.notYet')}</span>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="muted small">{t('rules')}</p>
    </main>
  )
}
