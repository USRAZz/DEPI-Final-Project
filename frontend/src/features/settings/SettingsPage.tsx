// Account (password, language) for everyone; users, invitations and roles for the admin.
import { useState, type FormEvent } from 'react'
import { changePassword, getCompany, inviteUser, listUsers, updateUser } from '../../api/client'
import type { InviteOut, Role, User } from '../../api/types'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { formatDate, vendorName } from '../../shared/format'
import { KeyIcon, PlusIcon } from '../../shared/icons'
import { Badge, Card, ErrorBanner, LoadError, Loading, Ltr, Notice, PageHeader } from '../../shared/ui'
import { useAction, useAsync } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }
const ROLES: Role[] = ['viewer', 'accountant', 'approver', 'admin']

function PasswordCard() {
  const t = useT(messages)
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [ok, setOk] = useState(false)
  const save = useAction(async () => {
    await changePassword(current, next)
    setOk(true)
    setCurrent('')
    setNext('')
  })
  return (
    <Card title={t('password.title')}>
      <form
        className="form"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          setOk(false)
          void save.call()
        }}
      >
        <div className="field">
          <label htmlFor="pw-current">{t('password.current')}</label>
          <input id="pw-current" type="password" dir="ltr" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="pw-new">{t('password.new')}</label>
          <input id="pw-new" type="password" dir="ltr" autoComplete="new-password" required minLength={8} value={next} onChange={(e) => setNext(e.target.value)} />
        </div>
        <ErrorBanner error={save.error} onClose={save.clearError} />
        {ok && <Notice>{t('password.done')}</Notice>}
        <div className="actions">
          <button type="submit" className="btn btn--primary" disabled={save.busy}>
            <KeyIcon size={16} /> {t('password.submit')}
          </button>
        </div>
      </form>
    </Card>
  )
}

function InviteCard({ onDone }: { onDone: (r: InviteOut) => void }) {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const [form, setForm] = useState({ email: '', full_name: '', role: 'accountant' as Role })
  const send = useAction(async () => {
    const res = await inviteUser({ ...form, language: lang })
    onDone(res)
    setForm({ email: '', full_name: '', role: 'accountant' })
  })
  return (
    <form
      className="grid-3"
      onSubmit={(e: FormEvent) => {
        e.preventDefault()
        void send.call()
      }}
    >
      <div className="field">
        <label htmlFor="inv-name">{t('invite.name')}</label>
        <input id="inv-name" required minLength={2} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
      </div>
      <div className="field">
        <label htmlFor="inv-email">{t('invite.email')}</label>
        <input id="inv-email" type="email" dir="ltr" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
      </div>
      <div className="field">
        <label htmlFor="inv-role">{t('invite.role')}</label>
        <select id="inv-role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {shell(`roles.${r}`)}
            </option>
          ))}
        </select>
      </div>
      <ErrorBanner error={send.error} onClose={send.clearError} />
      <div className="actions grid-full">
        <button type="submit" className="btn btn--primary" disabled={send.busy}>
          <PlusIcon size={16} /> {t('invite.submit')}
        </button>
        <span className="muted small">{t('invite.note')}</span>
      </div>
    </form>
  )
}

function UsersCard({ me }: { me: User }) {
  const t = useT(messages)
  const shell = useShellT()
  const { lang } = useLanguage()
  const state = useAsync(listUsers, [])
  const [invited, setInvited] = useState<InviteOut | null>(null)
  const change = useAction(async (id: number, body: { role?: Role; is_active?: boolean }) => {
    await updateUser(id, body)
    state.reload()
  })

  return (
    <Card title={t('users.title')} className="card--flush">
      <div className="card__body">
        <InviteCard
          onDone={(r) => {
            setInvited(r)
            state.reload()
          }}
        />
        {invited && (
          <Notice tone="warn">
            {t('invite.done', { name: invited.user.full_name })} <Ltr><code className="secret">{invited.temporary_password}</code></Ltr> · {t('invite.once')}
          </Notice>
        )}
        <ErrorBanner error={change.error} onClose={change.clearError} />
      </div>
      {state.status === 'loading' && <Loading />}
      {state.status === 'error' && <LoadError error={state.error} />}
      {state.status === 'ready' && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">{t('users.name')}</th>
                <th scope="col">{t('users.email')}</th>
                <th scope="col">{t('users.role')}</th>
                <th scope="col">{t('users.since')}</th>
                <th scope="col">{t('users.state')}</th>
              </tr>
            </thead>
            <tbody>
              {state.data.map((u) => (
                <tr key={u.id}>
                  <td>
                    <strong>{u.full_name}</strong> {u.id === me.id && <Badge tone="info">{t('users.you')}</Badge>}
                  </td>
                  <td>
                    <Ltr>{u.email}</Ltr>
                  </td>
                  <td>
                    <select aria-label={t('users.role')} value={u.role} disabled={u.id === me.id || change.busy} onChange={(e) => void change.call(u.id, { role: e.target.value as Role })}>
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {shell(`roles.${r}`)}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="muted small">{formatDate(u.created_at, lang)}</td>
                  <td>
                    {u.id === me.id ? (
                      <Badge tone="ok">{t('users.active')}</Badge>
                    ) : (
                      <button type="button" className={`btn btn--small ${u.is_active ? 'btn--outline' : 'btn--primary'}`} disabled={change.busy} onClick={() => void change.call(u.id, { is_active: !u.is_active })}>
                        {u.is_active ? t('users.deactivate') : t('users.activate')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

export function SettingsPage() {
  const t = useT(messages)
  const shell = useShellT()
  const auth = useAuth()
  const company = useAsync(getCompany, [])
  const { lang } = useLanguage()
  if (auth.status !== 'signed-in') return null
  const me = auth.user

  return (
    <main className="page">
      <PageHeader title={t('title')} subtitle={t('subtitle')} />
      <div className="row">
        <div className="col-narrow">
          <Card title={t('account.title')}>
            <dl className="facts facts--tight">
              <div>
                <dt>{t('account.name')}</dt>
                <dd>{me.full_name}</dd>
              </div>
              <div>
                <dt>{t('account.email')}</dt>
                <dd>
                  <Ltr>{me.email}</Ltr>
                </dd>
              </div>
              <div>
                <dt>{t('account.role')}</dt>
                <dd>{shell(`roles.${me.role}`)}</dd>
              </div>
              <div>
                <dt>{t('account.company')}</dt>
                <dd><bdi>{company.status === 'ready' ? vendorName(company.data.name, lang) : '…'}</bdi></dd>
              </div>
            </dl>
          </Card>
          <PasswordCard />
        </div>
        <div className="col-wide">
          {me.role === 'admin' ? (
            <UsersCard me={me} />
          ) : (
            <Card title={t('roles.title')}>
              <ul className="plain-list">
                {ROLES.map((r) => (
                  <li key={r}>
                    <strong>{shell(`roles.${r}`)}</strong> — <span className="muted">{t(`roles.${r}`)}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      </div>
    </main>
  )
}
