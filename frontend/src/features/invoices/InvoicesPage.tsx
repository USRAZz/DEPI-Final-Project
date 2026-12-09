// Invoice list and upload (POST /v1/invoices/upload).
import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { importEtaInvoices, listInvoices, uploadInvoice } from '../../api/client'
import type { InvoiceStatus, InvoiceView } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useT } from '../../app/i18n'
import { displayId, formatAmount, formatDate, vendorName } from '../../shared/format'
import { UploadIcon } from '../../shared/icons'
import { Card, Empty, ErrorBanner, IssueList, LoadError, Loading, Ltr, Notice, PageHeader, StatusBadge, Tabs } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
const ACCEPT = '.pdf,.png,.jpg,.jpeg,.webp,.tif,.tiff,.json'
type Filter = 'all' | 'attention' | 'VALIDATED' | 'PENDING_APPROVAL' | 'PAID_SIMULATED'
const ATTENTION: InvoiceStatus[] = ['FLAGGED', 'NEEDS-REVIEW']

/** The extractor's codes plus "duplicate" when the invoice points to an earlier one (shown once). */
export function issueCodes(issues: string[], duplicateOf: number | null): string[] {
  const duplicate = duplicateOf !== null || issues.includes('POSSIBLE_DUPLICATE')
  const rest = issues.filter((c) => c !== 'POSSIBLE_DUPLICATE')
  return [...new Set([...rest, ...(duplicate ? ['DUPLICATE_INVOICE'] : [])])]
}

function Uploader({ onDone }: { onDone: (v: InvoiceView) => void }) {
  const t = useT(messages)
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [etaErrors, setEtaErrors] = useState<string[]>([])
  const upload = useAction(async (file: File) => {
    setEtaErrors([])
    if (file.name.toLowerCase().endsWith('.json')) {
      // an Egyptian e-invoice (ETA) document: imported as is, no reader
      let documents: unknown
      try {
        documents = JSON.parse(await file.text())
      } catch {
        throw new Error(t('upload.etaBadJson'))
      }
      const results = await importEtaInvoices(documents)
      setEtaErrors(results.filter((r) => !r.ok).map((r) => t('upload.etaFailed', { n: r.index + 1, why: r.errors.join('; ') })))
      const firstOk = results.find((r) => r.ok && r.invoice)
      if (firstOk?.invoice) onDone(firstOk.invoice)
      return firstOk?.invoice ?? null
    }
    const view = await uploadInvoice(file)
    onDone(view)
    return view
  })

  function pick(files: FileList | null) {
    if (files && files[0]) void upload.call(files[0])
  }

  function drop(e: DragEvent) {
    e.preventDefault()
    setDrag(false)
    pick(e.dataTransfer.files)
  }

  return (
    <Card title={t('upload.title')}>
      <div
        className={`dropzone${drag ? ' dropzone--over' : ''}${upload.busy ? ' dropzone--busy' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDrag(true)
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={drop}
      >
        <UploadIcon size={28} />
        <strong>{upload.busy ? t('upload.reading') : t('upload.drop')}</strong>
        <span className="muted small">{t('upload.hint')}</span>
        <button type="button" className="btn btn--primary" onClick={() => input.current?.click()} disabled={upload.busy}>
          {t('upload.choose')}
        </button>
        <input ref={input} type="file" accept={ACCEPT} hidden aria-label={t('upload.choose')} onChange={(e) => pick(e.target.files)} />
      </div>
      <ErrorBanner error={upload.error} onClose={upload.clearError} />
      {etaErrors.length > 0 && (
        <Notice tone="warn">
          {etaErrors.map((e) => (
            <span key={e} className="block">
              {e}
            </span>
          ))}
        </Notice>
      )}
    </Card>
  )
}

export function InvoicesPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const auth = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [filter, setFilter] = useState<Filter>('all')
  const [query, setQuery] = useState(params.get('q') ?? '')
  const qParam = params.get('q')
  useEffect(() => {
    if (qParam !== null) setQuery(qParam) // the top-bar search lands here with ?q=
  }, [qParam])
  const [last, setLast] = useState<InvoiceView | null>(null)
  const [showUpload, setShowUpload] = useState(params.get('upload') === '1')
  const state = useAsync(() => listInvoices(), [])
  const canUpload = auth.can('admin', 'accountant')

  const rows = useMemo(() => {
    if (state.status !== 'ready') return []
    const q = query.trim().toLowerCase()
    return state.data.filter((r) => {
      if (filter === 'attention' && !ATTENTION.includes(r.status)) return false
      if (filter !== 'all' && filter !== 'attention' && r.status !== filter) return false
      if (q && !`${r.vendor_name ?? ''} ${r.invoice_number ?? ''} ${r.id}`.toLowerCase().includes(q)) return false
      return true
    })
  }, [state, filter, query])

  const count = (f: Filter) =>
    state.status !== 'ready' ? undefined : state.data.filter((r) => (f === 'all' ? true : f === 'attention' ? ATTENTION.includes(r.status) : r.status === f)).length

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')}>
        {canUpload && (
          <button type="button" className="btn btn--primary" onClick={() => setShowUpload((v) => !v)}>
            <UploadIcon size={16} /> {t('upload.button')}
          </button>
        )}
      </PageHeader>

      {canUpload && showUpload && (
        <Uploader
          onDone={(v) => {
            setLast(v)
            state.reload()
          }}
        />
      )}
      {last && (
        <Notice tone={last.invoice.status === 'VALIDATED' ? 'ok' : 'warn'}>
          {t('upload.done', { id: displayId('INV', last.invoice.id) })} <StatusBadge status={last.invoice.status} />{' '}
          <Link className="link" to={`/invoices/${last.invoice.id}`}>
            {t('upload.open')}
          </Link>
        </Notice>
      )}

      <Card className="card--flush">
        <div className="toolbar">
          <Tabs
            label={t('filter')}
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'all', label: t('tabs.all'), count: count('all') },
              { value: 'attention', label: t('tabs.attention'), count: count('attention') },
              { value: 'VALIDATED', label: t('tabs.validated'), count: count('VALIDATED') },
              { value: 'PENDING_APPROVAL', label: t('tabs.pending'), count: count('PENDING_APPROVAL') },
              { value: 'PAID_SIMULATED', label: t('tabs.paid'), count: count('PAID_SIMULATED') },
            ]}
          />
          <input className="search" type="search" placeholder={t('search')} aria-label={t('search')} value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        {state.status === 'loading' && <Loading />}
        {state.status === 'error' && <LoadError error={state.error} />}
        {state.status === 'ready' && rows.length === 0 && <Empty title={t('empty')} />}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="table table--hover">
              <thead>
                <tr>
                  <th scope="col">{t('col.number')}</th>
                  <th scope="col">{t('col.vendor')}</th>
                  <th scope="col">{t('col.date')}</th>
                  <th scope="col">{t('col.amount')}</th>
                  <th scope="col">{t('col.status')}</th>
                  <th scope="col">{t('col.issues')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} onClick={() => navigate(`/invoices/${r.id}`)} className="row-link">
                    <td>
                      <Link to={`/invoices/${r.id}`} className="link" onClick={(e) => e.stopPropagation()}>
                        <Ltr>{r.invoice_number ?? displayId('INV', r.id)}</Ltr>
                      </Link>
                    </td>
                    <td>
                      <bdi title={r.vendor_name ?? undefined}>{r.vendor_name ? vendorName(r.vendor_name, lang) : '—'}</bdi>
                    </td>
                    <td className="muted">{formatDate(r.invoice_date, lang)}</td>
                    <td className="num">{r.total_amount !== null ? formatAmount(r.total_amount, r.currency, lang) : '—'}</td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                    <td>
                      <IssueList codes={issueCodes(r.extraction_issues, r.duplicate_of)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </main>
  )
}
