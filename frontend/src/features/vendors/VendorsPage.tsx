// Vendor directory (GET /vendors) and adding a vendor (POST /vendors). A new account always starts on hold.
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { createVendor, listVendors } from '../../api/client'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { formatMoney, formatNumber, maskIban, vendorName } from '../../shared/format'
import { PlusIcon } from '../../shared/icons'
import { Badge, Card, Empty, ErrorBanner, LoadError, Loading, Ltr, Notice, PageHeader } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

function NewVendor({ onDone }: { onDone: (name: string) => void }) {
  const t = useT(messages)
  const [form, setForm] = useState({ name: '', tax_id: '', bank_name: '', iban: '' })
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value })
  const save = useAction(async () => {
    const body = Object.fromEntries(Object.entries(form).filter(([, v]) => v.trim() !== '')) as typeof form
    const res = await createVendor(body)
    onDone(res.vendor.name)
    setForm({ name: '', tax_id: '', bank_name: '', iban: '' })
  })
  return (
    <Card title={t('new.title')}>
      <form
        className="grid-2"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          void save.call()
        }}
      >
        <div className="field">
          <label htmlFor="v-name">{t('new.name')}</label>
          <input id="v-name" required minLength={2} value={form.name} onChange={set('name')} />
        </div>
        <div className="field">
          <label htmlFor="v-tax">{t('new.tax')}</label>
          <input id="v-tax" dir="ltr" value={form.tax_id} onChange={set('tax_id')} />
        </div>
        <div className="field">
          <label htmlFor="v-bank">{t('new.bank')}</label>
          <input id="v-bank" value={form.bank_name} onChange={set('bank_name')} placeholder="NBE / CIB / BM" />
        </div>
        <div className="field">
          <label htmlFor="v-iban">{t('new.iban')}</label>
          <input id="v-iban" dir="ltr" value={form.iban} onChange={set('iban')} placeholder="EG.. .... ...." />
        </div>
        <p className="muted small grid-full">{t('new.note')}</p>
        <ErrorBanner error={save.error} onClose={save.clearError} />
        <div className="actions grid-full">
          <button type="submit" className="btn btn--primary" disabled={save.busy}>
            {t('new.submit')}
          </button>
        </div>
      </form>
    </Card>
  )
}

export function VendorsPage() {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const auth = useAuth()
  const state = useAsync(() => listVendors(), [])
  const [adding, setAdding] = useState(false)
  const [added, setAdded] = useState<string | null>(null)
  const finance = auth.can('admin', 'accountant')

  return (
    <main className="page">
      <PageHeader title={t('list.title')} subtitle={t('list.subtitle')}>
        {finance && (
          <button type="button" className="btn btn--primary" onClick={() => setAdding((v) => !v)}>
            <PlusIcon size={16} /> {t('list.add')}
          </button>
        )}
      </PageHeader>
      {adding && (
        <NewVendor
          onDone={(name) => {
            setAdded(name)
            setAdding(false)
            state.reload()
          }}
        />
      )}
      {added && <Notice>{t('new.done', { name: added })}</Notice>}
      <Card className="card--flush">
        {state.status === 'loading' && <Loading />}
        {state.status === 'error' && <LoadError error={state.error} />}
        {state.status === 'ready' && state.data.length === 0 && <Empty title={t('list.empty')} />}
        {state.status === 'ready' && state.data.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">{t('list.vendor')}</th>
                  <th scope="col">{t('list.account')}</th>
                  <th scope="col">{t('list.invoices')}</th>
                  <th scope="col">{t('list.paid')}</th>
                  <th scope="col">{t('list.state')}</th>
                  <th scope="col" className="cell-end"><span className="visually-hidden">{t('list.action')}</span></th>
                </tr>
              </thead>
              <tbody>
                {state.data.map((v) => {
                  const verified = v.accounts.find((a) => a.status === 'verified')
                  return (
                    <tr key={v.vendor.id}>
                      <td>
                        <span className="vendor">
                          <span className="vendor__mark" aria-hidden="true">{vendorName(v.vendor.name, lang).charAt(0)}</span>
                          <bdi title={v.vendor.name}>{vendorName(v.vendor.name, lang)}</bdi>
                        </span>
                      </td>
                      <td>
                        {verified ? (
                          <span className="small">
                            {shell(`banks.${verified.bank_name}`, { defaultValue: verified.bank_name })} · <Ltr>{maskIban(verified.iban)}</Ltr>
                          </span>
                        ) : (
                          <span className="muted small">{t('list.noAccount')}</span>
                        )}
                      </td>
                      <td className="num">{formatNumber(v.invoices, lang)}</td>
                      <td className="num">{formatMoney(v.paid_total, lang)}</td>
                      <td>{v.pending_change ? <Badge tone="warn">{t('onHold')}</Badge> : verified ? <Badge tone="ok">{t('list.verified')}</Badge> : <Badge tone="neutral">{t('list.noAccountShort')}</Badge>}</td>
                      <td className="cell-end">
                        <Link to={`/vendors/${v.vendor.id}/bank-change`} className="btn btn--outline btn--small">
                          {v.pending_change ? t('list.review') : t('list.bank')}
                        </Link>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </main>
  )
}
