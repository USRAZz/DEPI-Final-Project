import { useEffect, useRef, useState, type ComponentType, type FormEvent } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { getCompany, listPaymentRequests, updateMe } from '../api/client'
import type { Role } from '../api/types'
import { AssistantChat } from '../features/agent-chat/AssistantChat'
import { Avatar, Logo, initials } from '../shared/brand'
import { vendorName } from '../shared/format'
import {
  CaretDownIcon,
  ChartIcon,
  FilesIcon,
  GearIcon,
  GlobeIcon,
  HomeIcon,
  LogIcon,
  LogoutIcon,
  MoonIcon,
  ReceiptIcon,
  SearchIcon,
  ShieldIcon,
  SignatureIcon,
  SparkIcon,
  StoreIcon,
  SunIcon,
  WalletIcon,
} from '../shared/icons'
import { Loading } from '../shared/ui'
import { useAsync } from '../shared/useAsync'
import { useAuth } from './auth'
import { useLanguage, useShellT } from './i18n'
import { useTheme } from './theme'
import type { FeatureRoute } from './types'

type IconType = ComponentType<{ size?: number }>

const ICONS: Record<string, IconType> = {
  '/': HomeIcon,
  '/invoices': FilesIcon,
  '/payments': SignatureIcon,
  '/vendors': StoreIcon,
  '/reports': ChartIcon,
  '/security': ShieldIcon,
  '/audit': LogIcon,
  '/expenses': ReceiptIcon,
  '/settings': GearIcon,
  '/billing': WalletIcon,
}

function allowed(r: FeatureRoute, role: Role) {
  return !r.roles || r.roles.includes(role)
}

function byOrder(a: FeatureRoute, b: FeatureRoute) {
  return (a.order ?? Infinity) - (b.order ?? Infinity)
}

/** Top-bar tabs: routes marked "tab", plus "menu" routes this role gets promoted to a tab (Control for admins). */
function tabRoutes(routes: FeatureRoute[], role: Role) {
  return routes
    .filter((r) => allowed(r, role) && (r.nav === 'tab' || (r.nav === 'menu' && r.tabRoles?.includes(role))))
    .sort(byOrder)
}

function menuRoutes(routes: FeatureRoute[], role: Role) {
  return routes.filter((r) => allowed(r, role) && r.nav === 'menu' && !r.tabRoles?.includes(role)).sort(byOrder)
}

function isActive(r: FeatureRoute, pathname: string) {
  const paths = [r.navTo ?? r.path, ...(r.activeFor ?? [])]
  return paths.some((p) => (p === '/' ? pathname === '/' : pathname === p || pathname.startsWith(`${p}/`)))
}

function useClickOutside(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    function onDown(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) close()
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') close()
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, close])
  return ref
}

export function Layout({ routes }: { routes: FeatureRoute[] }) {
  const t = useShellT()
  const auth = useAuth()
  const { lang, setLang } = useLanguage()
  const { theme, toggle: toggleTheme } = useTheme()
  const location = useLocation()
  const navigate = useNavigate()
  const [dock, setDock] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)
  const closeMenu = () => setMenuOpen(false)
  const menuRef = useClickOutside(menuOpen, closeMenu)
  const signedIn = auth.status === 'signed-in'
  const company = useAsync(() => (signedIn ? getCompany() : Promise.resolve(null)), [auth.status, auth.user?.company_id])
  const pending = useAsync(
    () => (signedIn ? listPaymentRequests('PENDING_APPROVAL').then((rows) => rows.length).catch(() => 0) : Promise.resolve(0)),
    [auth.status, location.pathname],
  )
  const nextLang = lang === 'ar' ? 'en' : 'ar'
  const onAssistantPage = location.pathname.startsWith('/assistant')

  useEffect(() => setMenuOpen(false), [location.pathname])
  useEffect(() => {
    if (onAssistantPage) setDock(false)
  }, [onAssistantPage])

  // "/" focuses search, as in most finance tools; ignored while typing in a field.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const target = e.target as HTMLElement
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return
      if (target.closest('input, textarea, select, [contenteditable="true"]')) return
      e.preventDefault()
      searchRef.current?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  if (auth.status === 'loading') return <main className="page"><Loading /></main>
  if (auth.status !== 'signed-in') return <Outlet />
  const user = auth.user
  const tabs = tabRoutes(routes, user.role)
  const more = menuRoutes(routes, user.role)
  const pendingCount = pending.status === 'ready' ? pending.data : 0
  const companyName = company.status === 'ready' && company.data ? vendorName(company.data.name, lang) : ''

  function switchLanguage() {
    setLang(nextLang)
    void updateMe({ language: nextLang }).catch(() => undefined) // remembered on the account; the switch works anyway
  }

  function search(e: FormEvent) {
    e.preventDefault()
    const q = query.trim()
    navigate(q ? `/invoices?q=${encodeURIComponent(q)}` : '/invoices')
  }

  function tabLink(r: FeatureRoute, variant: 'navtab' | 'bottom') {
    const Icon = ICONS[r.path] ?? FilesIcon
    const active = isActive(r, location.pathname)
    const count = r.path === '/payments' && pendingCount > 0 ? <span className="count-pill">{pendingCount}</span> : null
    return (
      <NavLink
        key={r.path}
        to={r.navTo ?? r.path}
        className={variant === 'navtab' ? `navtab${active ? ' active' : ''}` : active ? 'active' : ''}
        aria-current={active ? 'page' : undefined}
      >
        <Icon size={variant === 'navtab' ? 17 : 22} />
        <span>{r.label[lang]}</span>
        {count}
      </NavLink>
    )
  }

  return (
    <div className={`app${dock ? ' app--dock' : ''}`}>
      <a className="skip-link" href="#main">{t('skipToContent')}</a>
      <header className="topbar">
        <Link to="/" className="brand-link" aria-label={t('appName')}>
          <Logo name={t('appName')} />
        </Link>

        <nav className="navtabs" aria-label={t('menu')}>
          {tabs.map((r) => tabLink(r, 'navtab'))}
        </nav>

        <div className="topbar__end">
          <form className="search-box" role="search" onSubmit={search}>
            <SearchIcon size={16} />
            <label htmlFor="global-search" className="visually-hidden">{t('searchInvoices')}</label>
            <input
              id="global-search"
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('searchInvoices')}
              dir="auto"
            />
            <kbd aria-hidden="true">/</kbd>
          </form>

          {!onAssistantPage && (
            <button type="button" className="ask-btn" aria-pressed={dock} onClick={() => setDock((v) => !v)}>
              <SparkIcon size={16} />
              {t('ask')}
            </button>
          )}

          <button
            type="button"
            className="icon-btn"
            onClick={toggleTheme}
            aria-label={theme === 'dark' ? t('theme.light') : t('theme.dark')}
            title={theme === 'dark' ? t('theme.light') : t('theme.dark')}
          >
            {theme === 'dark' ? <SunIcon size={18} /> : <MoonIcon size={18} />}
          </button>

          {companyName && (
            <span className="workspace" title={companyName}>
              <bdi className="workspace__name">{companyName}</bdi>
              <span className="workspace__mark" aria-hidden="true">{initials(companyName).charAt(0)}</span>
            </span>
          )}

          <div className="menu" ref={menuRef}>
            <button
              type="button"
              className="menu__button"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label={t('accountMenu')}
              onClick={() => setMenuOpen((v) => !v)}
            >
              <Avatar name={user.full_name} size={34} solid />
              <CaretDownIcon size={12} />
            </button>
            {menuOpen && (
              <div className="menu__panel" role="menu">
                <div className="menu__head">
                  <Avatar name={user.full_name} size={38} solid />
                  <span>
                    <strong>{user.full_name}</strong>
                    <span className="muted small">{t(`roles.${user.role}`)}</span>
                  </span>
                </div>
                {more.map((r) => {
                  const Icon = ICONS[r.path] ?? FilesIcon
                  return (
                    <NavLink key={r.path} to={r.navTo ?? r.path} role="menuitem" className={`menu__item${isActive(r, location.pathname) ? ' active' : ''}`}>
                      <Icon size={17} />
                      {r.label[lang]}
                    </NavLink>
                  )
                })}
                {more.length > 0 && <div className="menu__sep" />}
                <button type="button" role="menuitem" className="menu__item" lang={nextLang} onClick={switchLanguage}>
                  <GlobeIcon size={17} />
                  {t('switchLanguage')}
                </button>
                <button type="button" role="menuitem" className="menu__item" onClick={toggleTheme}>
                  {theme === 'dark' ? <SunIcon size={17} /> : <MoonIcon size={17} />}
                  {theme === 'dark' ? t('theme.light') : t('theme.dark')}
                </button>
                <div className="menu__sep" />
                <button type="button" role="menuitem" className="menu__item" onClick={auth.signOut}>
                  <LogoutIcon size={17} />
                  {t('signOut')}
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className="app__body">
        <div id="main" className="app__main">
          <Outlet />
        </div>
        {dock && (
          <>
            <div className="scrim" onClick={() => setDock(false)} aria-hidden="true" />
            <aside className="dock" aria-label={t('ask')}>
              <AssistantChat variant="dock" onClose={() => setDock(false)} autoFocus />
            </aside>
          </>
        )}
      </div>

      <nav className="bottom-nav" aria-label={t('menuBottom')}>
        {tabs.slice(0, 5).map((r) => tabLink(r, 'bottom'))}
      </nav>
      {!onAssistantPage && !dock && (
        <button type="button" className="ask-fab" onClick={() => setDock(true)} aria-label={t('ask')}>
          <SparkIcon size={22} />
        </button>
      )}
    </div>
  )
}
