import { useState, type FormEvent } from 'react'
import { useAuth } from '../../app/auth'
import { formatDate, useLanguage, useT } from '../../app/i18n'
import { Badge, Card, PageHeader } from '../../shared/ui'
import ar from './locales/ar.json'
import en from './locales/en.json'
import { requestReport, type Report } from './reportsApi'

const messages = { ar, en }
const QUALITY_TONE = { passed: 'ok', numbers_checked: 'warn', fallback: 'neutral' } as const
const SUGGESTIONS = ['suggest.month', 'suggest.alerts', 'suggest.trend'] as const

/** The report's text as the writer sends it: lines starting with "- " are a list, other lines paragraphs. */
function Body({ text }: { text: string }) {
  const t = useT(messages)
  const blocks: { list: boolean; lines: string[] }[] = []
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const list = /^[-•]\s+/.test(line)
    const clean = line.replace(/^[-•]\s+/, '').replace(/^(other|others)(?=:)/i, t('category.other'))
    const last = blocks[blocks.length - 1]
    if (last && last.list === list && list) last.lines.push(clean)
    else blocks.push({ list, lines: [clean] })
  }
  return (
    <div className="report__body">
      {blocks.map((b, i) =>
        b.list ? (
          <ul key={i} className="report__list">
            {b.lines.map((l, j) => <li key={j} dir="auto">{l}</li>)}
          </ul>
        ) : (
          b.lines.map((l, j) => <p key={`${i}-${j}`} dir="auto">{l}</p>)
        ),
      )}
    </div>
  )
}

function ReportView({ report }: { report: Report }) {
  const t = useT(messages)
  const { lang } = useLanguage()
  return (
    <article className="report" dir={report.language === 'ar' ? 'rtl' : 'ltr'} lang={report.language}>
      <Card>
        <h2 className="card__title">{report.title}</h2>
        <p className="muted small">
          {formatDate(report.date_from, lang)} – {formatDate(report.date_to, lang)}{' '}
          <Badge tone={QUALITY_TONE[report.quality]}>{t(`quality.${report.quality}`)}</Badge>
        </p>
        <Body text={report.summary} />
      </Card>
      {report.sections.map((s) => (
        <Card key={s.key} title={s.heading}>
          <Body text={s.body} />
        </Card>
      ))}
      {(report.notes.length > 0 || Object.keys(report.models).length > 0) && (
      <details className="tech-details no-print">
        <summary>{t('technical')}</summary>
        {report.notes.length > 0 && (
          <ul className="plain-list">
            {report.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
        {Object.keys(report.models).length > 0 && (
          <p>
            {t('models')} {Object.entries(report.models).map(([m, n]) => `${m} ×${n}`).join(' · ')}
          </p>
        )}
      </details>
      )}
    </article>
  )
}

export function ReportsPage() {
  const t = useT(messages)
  const auth = useAuth()
  const [request, setRequest] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function generate(e: FormEvent) {
    e.preventDefault()
    if (!request.trim() || busy || auth.status !== 'signed-in') return
    setBusy(true)
    setError(null)
    try {
      setReport(await requestReport(request.trim()))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')}>
        {report && (
          <button type="button" className="btn btn--outline no-print" onClick={() => window.print()}>
            {t('print')}
          </button>
        )}
      </PageHeader>
      <form onSubmit={generate} className="report-form no-print">
        <label htmlFor="report-input" className="visually-hidden">
          {t('inputLabel')}
        </label>
        <input id="report-input" dir="auto" value={request} onChange={(e) => setRequest(e.target.value)}
               placeholder={t('placeholder')} maxLength={2000} disabled={busy} />
        <button type="submit" className="btn btn--primary" disabled={busy || !request.trim() || auth.status !== 'signed-in'}>
          {busy ? t('working') : t('generate')}
        </button>
      </form>
      <div className="chat__suggest no-print">
        {SUGGESTIONS.map((k) => (
          <button key={k} type="button" onClick={() => setRequest(t(k))}>
            {t(k)}
          </button>
        ))}
      </div>
      {!report && !error && !busy && <p className="muted">{t('empty')}</p>}
      {error && (
        <p className="banner banner--danger" role="alert">
          {t('error')} <span className="muted">({error})</span>
        </p>
      )}
      {report && <ReportView report={report} />}
    </main>
  )
}
