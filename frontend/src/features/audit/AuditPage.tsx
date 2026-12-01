// The company's hash-chained audit log (GET /audit, read from the gateway).
import { useMemo, useState } from 'react'
import { getAudit } from '../../api/client'
import type { AuditEntry } from '../../api/types'
import { useLanguage, useT } from '../../app/i18n'
import { formatDateTime } from '../../shared/format'
import { Badge, Card, Empty, LoadError, Loading, Ltr, PageHeader, type Tone } from '../../shared/ui'
import { useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
const DECISION_TONE: Record<string, Tone> = { ALLOW: 'ok', PENDING_APPROVAL: 'warn', BLOCK: 'danger', APPROVED: 'ok', REJECTED: 'danger' }

function Params({ entry }: { entry: AuditEntry }) {
  const shown = Object.entries(entry.parameters).filter(([, v]) => v !== null && v !== '' && !(Array.isArray(v) && v.length === 0))
  if (!shown.length) return null
  return (
    <span className="muted small params" dir="ltr">
      {shown.map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(',') : typeof v === 'object' ? JSON.stringify(v) : String(v)}`).join(' · ')}
    </span>
  )
}

export function AuditPage() {
  const t = useT(messages)
  const { lang } = useLanguage()
  const state = useAsync(() => getAudit(500), [])
  const [action, setAction] = useState('')

  const actions = useMemo(() => (state.status === 'ready' ? [...new Set(state.data.entries.map((e) => e.action))].sort() : []), [state])

  if (state.status === 'loading') return <main className="page"><Loading /></main>
  if (state.status === 'error') return <main className="page"><LoadError error={state.error} /></main>
  const log = state.data
  const rows = log.entries.filter((e) => !action || e.action === action)

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')}>
        <Badge tone={log.chain_ok ? 'ok' : 'danger'}>{log.chain_ok ? t('chainOk', { n: log.total }) : t('chainBroken', { id: log.first_broken_id ?? '?' })}</Badge>
      </PageHeader>
      {log.head_hash && (
        <p className="muted small">
          {t('head')} <Ltr>{log.head_hash.slice(0, 16)}…</Ltr>
        </p>
      )}
      <Card className="card--flush">
        <div className="toolbar">
          <label className="small muted" htmlFor="audit-action">
            {t('filter')}
          </label>
          <select id="audit-action" value={action} onChange={(e) => setAction(e.target.value)}>
            <option value="">{t('all')}</option>
            {actions.map((a) => (
              <option key={a} value={a}>
                {t(`action.${a}`, { defaultValue: a })}
              </option>
            ))}
          </select>
        </div>
        {rows.length === 0 ? (
          <Empty title={t('empty')} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">{t('col.time')}</th>
                  <th scope="col">{t('col.action')}</th>
                  <th scope="col">{t('col.decision')}</th>
                  <th scope="col">{t('col.details')}</th>
                  <th scope="col">{t('col.hash')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((e) => (
                  <tr key={e.id}>
                    <td className="num muted">{e.id}</td>
                    <td className="muted small">{formatDateTime(e.timestamp, lang)}</td>
                    <td>
                      <strong>{t(`action.${e.action}`, { defaultValue: e.action })}</strong>
                      <div className="muted small">
                        {e.source_service}
                        {e.user_id ? ` · ${t('user', { id: e.user_id })}` : ''}
                      </div>
                    </td>
                    <td>{e.decision ? <Badge tone={DECISION_TONE[e.decision] ?? 'neutral'}>{e.decision}</Badge> : <span className="muted">—</span>}</td>
                    <td className="cell-wrap">
                      {e.result && <div className="small" dir="auto">{e.result}</div>}
                      <Params entry={e} />
                    </td>
                    <td>
                      <Ltr>
                        <code className="hash">{e.entry_hash.slice(0, 10)}</code>
                      </Ltr>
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
