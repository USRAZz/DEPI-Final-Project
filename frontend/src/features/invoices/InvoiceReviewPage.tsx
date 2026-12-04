import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { getInvoiceView, invoiceFileUrl, listVendors, proposePayment, reviewInvoice } from '../../api/client'
import type { InvoiceData, InvoiceView, VendorView } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useT } from '../../app/i18n'
import { displayId, formatAmount, formatDate, formatNumber, vendorName } from '../../shared/format'
import { AlertIcon } from '../../shared/icons'
import { Badge, Card, ErrorBanner, IssueList, LoadError, Loading, Ltr, Notice, StatusBadge } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import { issueCodes } from './InvoicesPage'
import ar from './locales/review.ar.json'
import en from './locales/review.en.json'

const messages = { ar, en }

const LOW_CONFIDENCE = 0.8

type FieldKey = 'invoice_no' | 'date' | 'vendor' | 'amount' | 'iban'

// Codes and amounts are typed left-to-right even in the Arabic UI. The IBAN is shown, never editable: payments go
// only to the vendor's verified account.
const FIELDS: { key: FieldKey; ltr?: boolean; readOnly?: boolean }[] = [
  { key: 'invoice_no', ltr: true },
  { key: 'date', ltr: true },
  { key: 'vendor' },
  { key: 'amount', ltr: true },
  { key: 'iban', ltr: true, readOnly: true },
]

function Preview({ view }: { view: InvoiceView }) {
  const t = useT(messages)
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    let made: string | null = null
    setUrl(null)
    setFailed(false)
    if (view.has_file) {
      invoiceFileUrl(view.invoice.id).then(
        (u) => {
          made = u
          if (alive) setUrl(u)
        },
        () => alive && setFailed(true),
      )
    }
    return () => {
      alive = false
      if (made) URL.revokeObjectURL(made)
    }
  }, [view.invoice.id, view.has_file])
  const isPdf = view.invoice.file_key.toLowerCase().endsWith('.pdf')
  if (!url) {
    const message = !view.has_file ? t('preview.none') : failed ? t('preview.failed') : t('preview.loading')
    return <div className="preview muted">{message}</div>
  }
  return isPdf ? <iframe className="preview preview--file" src={url} title={t('preview')} /> : <img className="preview preview--file" src={url} alt={t('preview')} />
}

export function InvoiceReviewPage() {
  const { invoiceId = '' } = useParams()
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const navigate = useNavigate()
  const state = useAsync(() => getInvoiceView(Number(invoiceId)), [invoiceId])
  const vendors = useAsync(() => listVendors(), [])
  const [edits, setEdits] = useState<Partial<Record<FieldKey, string>>>({})
  const [vendorId, setVendorId] = useState<number | ''>('')
  const [done, setDone] = useState<string | null>(null)
  const finance = auth.can('admin', 'accountant')

  const review = useAction(async (action: 'validate' | 'not_duplicate' | 'reject') => {
    const fields = Object.fromEntries(Object.entries(edits).filter(([k, v]) => k !== 'iban' && v !== undefined && v !== '')) as Record<string, string>
    const res = await reviewInvoice(Number(invoiceId), {
      action,
      ...(Object.keys(fields).length ? { fields } : {}),
      ...(vendorId !== '' ? { vendor_id: vendorId } : {}),
    })
    setEdits({})
    setDone(action)
    state.reload()
    return res
  })

  const propose = useAction(async (view: InvoiceView) => {
    const f = view.invoice.fields!
    const res = await proposePayment(
      { invoice_id: view.invoice.id, vendor_id: view.invoice.vendor_id!, amount: f.amount, currency: f.currency },
      'sent for approval from the invoice screen',
    )
    if (res.payment_request) navigate(`/payments/${res.payment_request.request.id}`)
    return res
  })

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const view = state.data
  const { invoice } = view
  const fields = invoice.fields
  const confidence = fields && Object.keys(fields.field_confidence).length ? Math.min(...Object.values(fields.field_confidence), 1) : invoice.ocr_confidence ?? 1
  const editable = finance && !['PENDING_APPROVAL', 'PAID_SIMULATED'].includes(invoice.status)
  const canPropose = finance && invoice.status === 'VALIDATED' && invoice.vendor_id !== null && fields !== null && !view.payment_request_id
  const codes = issueCodes(invoice.extraction_issues, invoice.duplicate_of)

  return (
    <main className="page">
      <div className="page__head">
        <h1 className="page__title">
          {t('title')} <Ltr>{fields?.invoice_no ?? displayId('INV', invoice.id)}</Ltr>
          <StatusBadge status={invoice.status} />
        </h1>
        <div className="page__actions">
          {view.payment_request_id && (
            <Link to={`/payments/${view.payment_request_id}`} className="btn btn--outline">
              {t('openPayment', { id: displayId('PR', view.payment_request_id) })}
            </Link>
          )}
          {canPropose && (
            <button type="button" className="btn btn--primary" onClick={() => void propose.call(view)} disabled={propose.busy}>
              {propose.busy ? t('actions.sending') : t('actions.propose')}
            </button>
          )}
        </div>
      </div>
      <ErrorBanner error={propose.error} onClose={propose.clearError} />

      {invoice.extraction_issues.includes('SUSPICIOUS_INSTRUCTIONS') && (
        <div className="banner banner--danger" role="alert">
          <span className="text-danger"><AlertIcon /></span>
          <span className="alert__text">
            <span className="banner__title">{t('suspicious.title')}</span>
            <span>{t('suspicious.body')}</span>
          </span>
        </div>
      )}
      {invoice.duplicate_of && (
        <div className="banner banner--danger" role="alert">
          <span className="text-danger"><AlertIcon /></span>
          <span className="alert__text">
            <span className="banner__title">{t('duplicate.title')}</span>
            <span>
              {t('duplicate.body')}{' '}
              {view.duplicate_of_invoice && (
                <Link to={`/invoices/${view.duplicate_of_invoice.id}`} className="link">
                  <Ltr>{view.duplicate_of_invoice.fields?.invoice_no ?? displayId('INV', view.duplicate_of_invoice.id)}</Ltr>
                </Link>
              )}
            </span>
          </span>
        </div>
      )}

      <div className="row">
        <div className="col-narrow">
          <Card title={t('preview')} actions={<span className="muted small">{t(`source.${invoice.source}`)}</span>}>
            <Preview view={view} />
            <dl className="facts facts--tight">
              <div>
                <dt>{t('meta.received')}</dt>
                <dd>{formatDate(invoice.created_at, lang)}</dd>
              </div>
              <div>
                <dt>{t('meta.category')}</dt>
                <dd>{invoice.category ?? '—'}</dd>
              </div>
              <div>
                <dt>{t('meta.ocr')}</dt>
                <dd>{invoice.ocr_confidence !== null ? `${formatNumber(Math.round(invoice.ocr_confidence * 100), lang)}%` : '—'}</dd>
              </div>
            </dl>
            {codes.length > 0 && (
              <>
                <p className="small muted">{t('meta.issues')}</p>
                <IssueList codes={codes} />
              </>
            )}
          </Card>
        </div>

        <div className="col-wide">
          <Card title={t('fields.title')} actions={fields && <span className="muted small">{t('fields.confidence', { value: formatNumber(Math.round(confidence * 100), lang) })}</span>}>
            {fields ? (
              <form className="grid-2" onSubmit={(e) => e.preventDefault()}>
                {FIELDS.map(({ key, ltr, readOnly }) => (
                  <FieldInput
                    key={`${key}-${invoice.id}-${invoice.status}`}
                    name={key}
                    ltr={ltr}
                    fields={fields}
                    lang={lang}
                    label={t(`fields.${key}`)}
                    lowHint={t('fields.lowConfidence')}
                    missingHint={t('fields.missing')}
                    readOnly={readOnly || !editable}
                    onChange={(v) => setEdits((e) => ({ ...e, [key]: v }))}
                  />
                ))}
              </form>
            ) : (
              <p className="muted">{t('fields.none')}</p>
            )}

            {editable && (
              <div className="field">
                <label htmlFor="vendor-select">{t('fields.vendorRecord')}</label>
                <select
                  id="vendor-select"
                  value={vendorId === '' ? (invoice.vendor_id ?? '') : vendorId}
                  onChange={(e) => setVendorId(e.target.value ? Number(e.target.value) : '')}
                >
                  <option value="">{t('fields.noVendor')}</option>
                  {vendors.status === 'ready' && vendors.data.map((v: VendorView) => (
                    <option key={v.vendor.id} value={v.vendor.id}>
                      {vendorName(v.vendor.name, lang)}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {done && <Notice>{t(`outcome.${done}`)}</Notice>}
            <ErrorBanner error={review.error} onClose={review.clearError} />
            {editable && (
              <div className="actions">
                <button type="button" className="btn btn--primary" onClick={() => void review.call('validate')} disabled={review.busy}>
                  {t('actions.save')}
                </button>
                {invoice.duplicate_of && (
                  <button type="button" className="btn btn--outline" onClick={() => void review.call('not_duplicate')} disabled={review.busy}>
                    {t('actions.notDuplicate')}
                  </button>
                )}
                <button type="button" className="btn btn--danger" onClick={() => void review.call('reject')} disabled={review.busy}>
                  {t('actions.reject')}
                </button>
              </div>
            )}
            {!finance && <p className="muted small">{t('readOnly')}</p>}
          </Card>

          {fields && fields.line_items.length > 0 && (
            <Card title={t('lines.title')} className="card--flush">
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">{t('lines.description')}</th>
                      <th scope="col">{t('lines.quantity')}</th>
                      <th scope="col">{t('lines.unitPrice')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {fields.line_items.map((li, i) => (
                      <tr key={i}>
                        <td dir="auto">{li.description}</td>
                        <td className="num">{formatNumber(Number(li.quantity), lang)}</td>
                        <td className="num">{formatAmount(li.unit_price, fields.currency, lang)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
          {invoice.status === 'PAID_SIMULATED' && <Badge tone="ok">{t('paidNote')}</Badge>}
        </div>
      </div>
    </main>
  )
}

function FieldInput({ name, ltr, fields, lang, label, lowHint, missingHint, readOnly, onChange }: { name: FieldKey; ltr?: boolean; fields: InvoiceData; lang: string; label: string; lowHint: string; missingHint: string; readOnly?: boolean; onChange: (v: string) => void }) {
  const raw = fields[name] ?? ''
  // A missing value is always flagged, whatever the confidence.
  const low = !raw || (fields.field_confidence[name] ?? 1) < LOW_CONFIDENCE
  const id = `field-${name}`
  return (
    <div className={`field${low ? ' field--low' : ''}`}>
      <label htmlFor={id}>{label}</label>
      <input id={id} name={name} defaultValue={raw} readOnly={readOnly} dir={ltr ? 'ltr' : 'auto'} style={ltr && lang === 'ar' ? { textAlign: 'right' } : undefined} onChange={(e) => onChange(e.target.value)} />
      {low && <span className="field__hint">{raw ? lowHint : missingHint}</span>}
    </div>
  )
}
