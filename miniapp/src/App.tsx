import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { useApp } from './AppContext'
import { t } from './i18n'
import { haptic } from './tg'
import {
  BotFooter,
  IconGear,
  IconHome,
  IconList,
  IconShield,
  IconWrench,
} from './ui'
import Home from './pages/Home'
import Reports from './pages/Reports'
import Accounts from './pages/Accounts'
import Tools from './pages/Tools'
import Social from './pages/Social'
import Settings from './pages/Settings'
import Admin from './pages/Admin'

function Ambient() {
  return (
    <div className="ambient" aria-hidden>
      <div className="ambient-orb" />
      <div className="ambient-waves" />
      <div className="ambient-grain" />
    </div>
  )
}

function Nav() {
  const { lang } = useApp()
  const items = [
    { to: '/', label: t(lang, 'home'), end: true, icon: <IconHome /> },
    { to: '/reports', label: t(lang, 'reports'), icon: <IconShield /> },
    { to: '/accounts', label: t(lang, 'accounts'), icon: <IconList /> },
    { to: '/tools', label: t(lang, 'tools'), icon: <IconWrench /> },
    { to: '/settings', label: t(lang, 'settings'), icon: <IconGear /> },
  ]
  return (
    <div className="nav-shell">
      <nav className="nav">
        {items.map((it) => (
          <NavLink
            key={it.to}
            to={it.to}
            end={it.end}
            className={({ isActive }) => (isActive ? 'on' : undefined)}
            onClick={() => haptic('light')}
          >
            <span className="nav-glow" />
            {it.icon}
            <span className="nav-label">{it.label}</span>
            <span className="nav-bar" />
          </NavLink>
        ))}
      </nav>
    </div>
  )
}

function Boot() {
  const { lang } = useApp()
  return (
    <div className="boot fade">
      <div className="boot-ring" />
      <p className="muted">{t(lang, 'loading')}</p>
    </div>
  )
}

function BootError({ error }: { error: string }) {
  const { lang } = useApp()
  const nice =
    error === 'auth_expired'
      ? t(lang, 'authExpired')
      : error === 'network_error'
        ? t(lang, 'networkError')
        : `${t(lang, 'error')}: ${error}`
  return <div className="banner err fade">{nice}</div>
}

function Pages() {
  const location = useLocation()
  const { loading, error, me } = useApp()

  let body
  if (loading) body = <Boot />
  else if (error) body = <BootError error={error} />
  else if (!me) body = <BootError error="auth_failed" />
  else
    body = (
      <Routes location={location}>
        <Route path="/" element={<Home />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/accounts" element={<Accounts />} />
        <Route path="/tools" element={<Tools />} />
        <Route path="/social" element={<Social />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/admin" element={<Admin />} />
      </Routes>
    )

  return (
    <main className="page" key={location.pathname}>
      {body}
      <BotFooter />
    </main>
  )
}

export default function App() {
  return (
    <div className="stage" data-ui="neon-glass-20261008b">
      <Ambient />
      <div className="app">
        <Pages />
        <Nav />
      </div>
    </div>
  )
}
