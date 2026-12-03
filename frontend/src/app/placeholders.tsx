import { Link } from 'react-router-dom'
import { useShellT } from './i18n'

export function NotFound() {
  const t = useShellT()
  return (
    <main className="page">
      <div className="empty">
        <p className="empty__title">{t('notFound')}</p>
        <Link to="/" className="btn btn--outline">
          {t('backHome')}
        </Link>
      </div>
    </main>
  )
}

export function Forbidden() {
  const t = useShellT()
  return (
    <main className="page">
      <div className="empty">
        <p className="empty__title">{t('forbidden')}</p>
        <Link to="/" className="btn btn--outline">
          {t('backHome')}
        </Link>
      </div>
    </main>
  )
}
