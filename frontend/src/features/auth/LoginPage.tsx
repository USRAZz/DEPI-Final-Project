// Owner: Karim
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { login, signup } from '../../api/client'
import { useAuth } from '../../app/auth'
import { useLanguage, useShellT, useT } from '../../app/i18n'
import { GlobeIcon, ShieldIcon } from '../../shared/icons'
import { ErrorBanner } from '../../shared/ui'
import { useAction } from '../../shared/useAsync'
import ar from './locales/ar.json'
import en from './locales/en.json'

const messages = { ar, en }

// The sample users of services/api (app/store.py); their password is passwords.DEMO_PASSWORD.
const DEMO_PASSWORD = 'SecureFin@2026'
const DEMO_USERS = [
  { email: 'admin@example.com', role: 'admin' },
  { email: 'approver@example.com', role: 'approver' },
  { email: 'accountant1@example.com', role: 'accountant' },
  { email: 'accountant2@example.com', role: 'accountant' },
  { email: 'viewer@example.com', role: 'viewer' },
] as const
const SHOW_DEMO = (import.meta.env.VITE_SHOW_DEMO_USERS as string | undefined) !== 'false'

function AuthShell({ children }: { children: ReactNode }) {
  const t = useT(messages)
  const shell = useShellT()
  const { lang, setLang } = useLanguage()
  const next = lang === 'ar' ? 'en' : 'ar'
  return (
    <div className="auth">
      <aside className="auth__side">
        <div className="sidebar__brand">
          <span className="sidebar__mark">
            <ShieldIcon size={18} />
          </span>
          <span>{shell('appName')}</span>
        </div>
        <div className="auth__pitch">
          <h2>{t('pitch.title')}</h2>
          <ul>
            <li>{t('pitch.one')}</li>
            <li>{t('pitch.two')}</li>
            <li>{t('pitch.three')}</li>
            <li>{t('pitch.four')}</li>
          </ul>
        </div>
        <p className="auth__foot">{shell('footer')}</p>
      </aside>
      <main className="auth__main">
        <button type="button" className="lang-toggle auth__lang" lang={next} onClick={() => setLang(next)}>
          <GlobeIcon size={16} />
          {shell('switchLanguage')}
        </button>
        <div className="auth__card">{children}</div>
      </main>
    </div>
  )
}

export function LoginPage() {
  const t = useT(messages)
  const shell = useShellT()
  const auth = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const action = useAction(async () => auth.signIn(await login(email, password)))

  function submit(e: FormEvent) {
    e.preventDefault()
    void action.call()
  }

  return (
    <AuthShell>
      <h1 className="page__title">{t('title')}</h1>
      <p className="muted">{t('subtitle')}</p>
      <form className="form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="email">{t('email')}</label>
          <input id="email" type="email" autoComplete="username" dir="ltr" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="password">{t('password')}</label>
          <input id="password" type="password" autoComplete="current-password" dir="ltr" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        <ErrorBanner error={action.error} />
        <button type="submit" className="btn btn--primary btn--block" disabled={action.busy}>
          {action.busy ? t('signingIn') : t('submit')}
        </button>
      </form>
      <p className="muted small">
        {t('noAccount')}{' '}
        <Link to="/signup" className="link">
          {t('createCompany')}
        </Link>
      </p>
      {SHOW_DEMO && (
        <div className="demo">
          <p className="small">
            <strong>{t('demo.title')}</strong> · {t('demo.password')} <code dir="ltr">{DEMO_PASSWORD}</code>
          </p>
          <div className="demo__list">
            {DEMO_USERS.map((u) => (
              <button
                key={u.email}
                type="button"
                className="demo__user"
                onClick={() => {
                  setEmail(u.email)
                  setPassword(DEMO_PASSWORD)
                }}
              >
                <span dir="ltr">{u.email}</span>
                <span className="muted small">{shell(`roles.${u.role}`)}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </AuthShell>
  )
}

export function SignupPage() {
  const t = useT(messages)
  const auth = useAuth()
  const { lang } = useLanguage()
  const [form, setForm] = useState({ company_name: '', full_name: '', email: '', password: '' })
  const action = useAction(async () => auth.signIn(await signup({ ...form, language: lang })))
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value })

  return (
    <AuthShell>
      <h1 className="page__title">{t('signup.title')}</h1>
      <p className="muted">{t('signup.subtitle')}</p>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault()
          void action.call()
        }}
      >
        <div className="field">
          <label htmlFor="company">{t('signup.company')}</label>
          <input id="company" required minLength={2} value={form.company_name} onChange={set('company_name')} />
        </div>
        <div className="field">
          <label htmlFor="name">{t('signup.name')}</label>
          <input id="name" required minLength={2} value={form.full_name} onChange={set('full_name')} />
        </div>
        <div className="field">
          <label htmlFor="su-email">{t('email')}</label>
          <input id="su-email" type="email" dir="ltr" required value={form.email} onChange={set('email')} />
        </div>
        <div className="field">
          <label htmlFor="su-password">{t('password')}</label>
          <input id="su-password" type="password" dir="ltr" required minLength={8} autoComplete="new-password" value={form.password} onChange={set('password')} />
          <span className="muted small">{t('signup.passwordHint')}</span>
        </div>
        <ErrorBanner error={action.error} />
        <button type="submit" className="btn btn--primary btn--block" disabled={action.busy}>
          {t('signup.submit')}
        </button>
      </form>
      <p className="muted small">
        {t('signup.haveAccount')}{' '}
        <Link to="/login" className="link">
          {t('submit')}
        </Link>
      </p>
    </AuthShell>
  )
}
