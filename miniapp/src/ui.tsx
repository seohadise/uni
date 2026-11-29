import { Link } from 'react-router-dom'
import type { ReactNode } from 'react'
import { useApp } from './AppContext'
import { t } from './i18n'

export function IconUsers() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="9" cy="8" r="3" />
      <circle cx="16.5" cy="9" r="2.4" />
      <path d="M3.5 18.5c1.2-2.6 3.2-4 5.5-4s4.3 1.4 5.5 4" />
      <path d="M14 18.5c.7-1.6 1.9-2.6 3.4-2.8 1.4.2 2.5 1.1 3.1 2.8" />
    </svg>
  )
}

export function IconClock() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 8v4.5l3 1.5" />
    </svg>
  )
}

export function IconShield() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M12 3 5 6.5v5.2c0 4.2 2.8 7.8 7 9.3 4.2-1.5 7-5.1 7-9.3V6.5L12 3Z" />
      <path d="m9.2 12.2 1.9 1.9 3.8-4" />
    </svg>
  )
}

export function IconFolder() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4.2l1.6 1.8H19a1.5 1.5 0 0 1 1.5 1.5V17A1.5 1.5 0 0 1 19 18.5H5A1.5 1.5 0 0 1 3.5 17V7.5Z" />
    </svg>
  )
}

export function IconWrench() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.5-2.5 2.5-2.5Z" />
    </svg>
  )
}

export function IconGear() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3.5v2.1M12 18.4v2.1M3.5 12h2.1M18.4 12h2.1M6.2 6.2l1.5 1.5M16.3 16.3l1.5 1.5M17.8 6.2l-1.5 1.5M7.7 16.3l-1.5 1.5" />
    </svg>
  )
}

export function IconUserPlus() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="10" cy="8" r="3.2" />
      <path d="M4.2 19c1.3-2.8 3.4-4.2 5.8-4.2s4.5 1.4 5.8 4.2" />
      <path d="M18 8v5M15.5 10.5H20.5" />
    </svg>
  )
}

export function IconHome() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-5v-6H10v6H5a1 1 0 0 1-1-1v-9.5Z" />
    </svg>
  )
}

export function IconList() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M8 7h11M8 12h11M8 17h11" />
      <circle cx="4.5" cy="7" r="1" />
      <circle cx="4.5" cy="12" r="1" />
      <circle cx="4.5" cy="17" r="1" />
    </svg>
  )
}

export function IconChevron() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className="chev">
      <path d="M14.5 6.5 9 12l5.5 5.5" />
    </svg>
  )
}

export function BrandMark() {
  return (
    <div className="brand-mark" aria-hidden>
      <svg className="brand-mark-svg" viewBox="0 0 64 64">
        <defs>
          <linearGradient id="gBlue" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#5ee7ff" />
            <stop offset="100%" stopColor="#2f6bff" />
          </linearGradient>
          <radialGradient id="gGlow" cx="50%" cy="40%" r="55%">
            <stop offset="0%" stopColor="#5ee7ff" stopOpacity="0.55" />
            <stop offset="100%" stopColor="#5ee7ff" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle cx="32" cy="32" r="30" fill="url(#gGlow)" />
        <path
          d="M20 40c1.5-9 6-16 12-16s10.5 7 12 16c-3.5 3-7.5 4.5-12 4.5S23.5 43 20 40Z"
          fill="#0d1524"
          stroke="url(#gBlue)"
          strokeWidth="1.6"
        />
        <path
          d="M26 22c1.2-5 4-8.5 6-8.5s4.8 3.5 6 8.5"
          fill="none"
          stroke="url(#gBlue)"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
        <circle cx="28.2" cy="30.5" r="1.7" fill="#5ee7ff" />
        <circle cx="35.8" cy="30.5" r="1.7" fill="#5ee7ff" />
        <path
          d="M40 18.5 50 14l-2.2 10.2-3.6-3.1-4.2 2.4Z"
          fill="url(#gBlue)"
        />
      </svg>
    </div>
  )
}

export function BrandHeader({ compact = false }: { compact?: boolean }) {
  const { lang } = useApp()
  return (
    <header className={`brand-head ${compact ? 'compact' : ''}`}>
      <BrandMark />
      <div className="brand-copy">
        <h1 className="brand">
          <span className="brand-dot">.</span>
          {t(lang, 'brand')}
        </h1>
        <p className="tagline">{t(lang, 'tagline')}</p>
        <i className="brand-rule" />
      </div>
    </header>
  )
}

export function PageHeader({
  title,
  tone = 'cyan',
}: {
  title: string
  tone?: 'cyan' | 'magenta' | 'orange' | 'green'
}) {
  return (
    <div className={`page-head tone-${tone}`}>
      <h2 className="section-title">{title}</h2>
      <i className="brand-rule" />
    </div>
  )
}

export function StatCard({
  value,
  label,
  tone,
  icon,
}: {
  value: string | number
  label: string
  tone: 'cyan' | 'green'
  icon: ReactNode
}) {
  return (
    <div className={`glass-card stat-card tone-${tone}`}>
      <div className="ico-bubble">{icon}</div>
      <b>{value}</b>
      <span>{label}</span>
    </div>
  )
}

export function MenuCard({
  to,
  title,
  desc,
  tone,
  icon,
  onClick,
}: {
  to: string
  title: string
  desc: string
  tone: 'cyan' | 'blue' | 'orange' | 'green' | 'magenta'
  icon: ReactNode
  onClick?: () => void
}) {
  return (
    <Link to={to} className={`glass-card menu-card tone-${tone}`} onClick={onClick}>
      <div className="menu-card-top">
        <div className="ico-bubble">{icon}</div>
        <div className="menu-card-text">
          <h3>{title}</h3>
          <p>{desc}</p>
        </div>
      </div>
      <IconChevron />
    </Link>
  )
}

export function CtaCard({
  to,
  title,
  desc,
  onClick,
}: {
  to: string
  title: string
  desc: string
  onClick?: () => void
}) {
  return (
    <Link to={to} className="cta-card" onClick={onClick}>
      <div className="ico-bubble lg">
        <IconShield />
      </div>
      <div className="cta-copy">
        <h3>{title}</h3>
        <p>{desc}</p>
      </div>
      <span className="cta-go" aria-hidden>
        <svg viewBox="0 0 24 24">
          <path d="M10 6.5 15.5 12 10 17.5" />
        </svg>
      </span>
    </Link>
  )
}

export function BotFooter() {
  return (
    <footer className="bot-footer">
      <i />
      <a href="https://t.me/VetoReporterBot" target="_blank" rel="noreferrer">
        <svg viewBox="0 0 24 24" aria-hidden>
          <path
            d="M21.5 4.3 3.7 11.2c-1.2.5-1.2 1.1-.2 1.4l4.6 1.4 10.7-6.7c.5-.3 1-.1.6.2l-8.7 7.8-.3 4.5c.5 0 .7-.2 1-.5l2.3-2.2 4.8 3.5c.9.5 1.5.2 1.7-.8l3.1-14.6c.3-1.2-.4-1.8-1.4-1.4Z"
            fill="currentColor"
          />
        </svg>
        @VetoReporterBot
      </a>
      <i />
    </footer>
  )
}

export function Panel({
  children,
  className = '',
}: {
  children: ReactNode
  className?: string
}) {
  return <div className={`glass-card panel ${className}`.trim()}>{children}</div>
}
