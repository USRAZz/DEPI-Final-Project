import { useEffect, useState, type ComponentType } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { getCompany, updateMe } from '../api/client'
import {
  BuildingIcon,
  CardIcon,
  CheckIcon,
  FileIcon,
  GlobeIcon,
  GridIcon,
  LogIcon,
  LogoutIcon,
  MenuIcon,
  ShieldIcon,
  SparkIcon,
  UsersIcon,
  ChartIcon,
  XIcon,
} from '../shared/icons'
import { Loading } from '../shared/ui'
import { useAsync } from '../shared/useAsync'
import { useAuth } from './auth'
import { useLanguage, useShellT } from './i18n'
import type { FeatureRoute } from './types'

const ICONS: Record<string, ComponentType<{ size?: number }>> = {
  '/': GridIcon,
  '/invoices': FileIcon,
  '/payments': CardIcon,
  '/approvals': CheckIcon,
  '/vendors': BuildingIcon,
  '/audit': LogIcon,
  '/assistant': SparkIcon,
  '/reports': ChartIcon,
  '/security': ShieldIcon,
  '/settings': UsersIcon,
}

const SECTIONS = ['work', 'control', 'settings'] as const

function sidebarRoutes(routes: FeatureRoute[], role: string) {
  return routes
    .filter((r) => !r.hidden && (r.navTo || !r.path.includes(':')))
    .filter((r) => !r.roles || r.roles.includes(role as never))
    .sort((a, b) => (a.order ?? Infinity) - (b.order ?? Infinity))
}

function initials(name: string) {
  return name
    .split(/\s+/)
    .map((part) => part.charAt(0))
    .slice(0, 2)
    .join('')
    .toUpperCase()
}

export function Layout({ routes }: { routes: FeatureRoute[] }) {
  const t = useShellT()
  const auth = useAuth()
  const { lang, setLang } = useLanguage()
  const [open, setOpen] = useState(false)
  const location = useLocation()
  const company = useAsync(() => (auth.status === 'signed-in' ? getCompany() : Promise.resolve(null)), [auth.status, auth.user?.company_id])
  const nextLang = lang === 'ar' ? 'en' : 'ar'

  useEffect(() => setOpen(false), [location.pathname])

  if (auth.status === 'loading') return <main className="page"><Loading /></main>
  if (auth.status !== 'signed-in') return <Outlet />
  const user = auth.user
  const links = sidebarRoutes(routes, user.role)

  function switchLanguage() {
    setLang(nextLang)
    void updateMe({ language: nextLang }).catch(() => undefined) // remembered on the account; the switch works anyway
  }

  return (
    <div className={`shell${open ? ' shell--nav-open' : ''}`}>
      <nav className="sidebar" aria-label={t('menu')} id="main-nav">
        <div className="sidebar__brand">
          <span className="sidebar__mark">
            <ShieldIcon size={18} />
          </span>
          <span>{t('appName')}</span>
          <button type="button" className="sidebar__close" onClick={() => setOpen(false)} aria-label={t('closeMenu')}>
            <XIcon />
          </button>
        </div>
        {SECTIONS.map((section) => {
          const items = links.filter((r) => (r.section ?? 'work') === section)
          if (!items.length) return null
          return (
            <div key={section} className="sidebar__group">
              <div className="sidebar__section">{t(`section.${section}`)}</div>
              {items.map((r) => {
                const ItemIcon = ICONS[r.path] ?? FileIcon
                return (
                  <NavLink key={r.path} to={r.navTo ?? r.path} end={r.path === '/'} className="sidebar__link">
                    <ItemIcon />
                    {r.label[lang]}
                  </NavLink>
                )
              })}
            </div>
          )
        })}
        <div className="sidebar__foot">{t('footer')}</div>
      </nav>
      <div className="shell__scrim" onClick={() => setOpen(false)} aria-hidden="true" />

      <div className="shell__main">
        <header className="topbar">
          <div className="topbar__start">
            <button type="button" className="icon-btn menu-btn" aria-controls="main-nav" aria-expanded={open} onClick={() => setOpen(true)} aria-label={t('openMenu')}>
              <MenuIcon />
            </button>
            <span className="topbar__company">
              <BuildingIcon size={16} />
              <bdi>{company.status === 'ready' && company.data ? company.data.name : '…'}</bdi>
            </span>
          </div>
          <div className="topbar__end">
            <button type="button" className="lang-toggle" lang={nextLang} onClick={switchLanguage}>
              <GlobeIcon size={16} />
              {t('switchLanguage')}
            </button>
            <div className="user">
              <span className="user__avatar" aria-hidden="true">
                {initials(user.full_name)}
              </span>
              <span className="user__text">
                <span className="user__name">{user.full_name}</span>
                <span className="muted small">{t(`roles.${user.role}`)}</span>
              </span>
              <button type="button" className="icon-btn" onClick={auth.signOut} title={t('signOut')} aria-label={t('signOut')}>
                <LogoutIcon />
              </button>
            </div>
          </div>
        </header>
        <Outlet />
      </div>
    </div>
  )
}
