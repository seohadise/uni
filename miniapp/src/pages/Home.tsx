import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import {
  BrandHeader,
  CtaCard,
  IconClock,
  IconFolder,
  IconGear,
  IconUserPlus,
  IconUsers,
  IconWrench,
  MenuCard,
  StatCard,
} from '../ui'

export default function Home() {
  const { me, lang } = useApp()
  if (!me) return null

  const days = me.plus.active
    ? me.plus.days_left
    : me.normal.active
      ? me.normal.days_left
      : 0

  return (
    <div className="fade">
      <BrandHeader />

      {!me.has_access ? (
        <div className="banner">{t(lang, 'noAccess')}</div>
      ) : (
        <div className="stack stagger home-board">
          <div className="grid two">
            <StatCard
              tone="cyan"
              value={me.accounts_count}
              label={t(lang, 'accountsCount')}
              icon={<IconUsers />}
            />
            <StatCard
              tone="green"
              value={days}
              label={t(lang, 'daysLeft')}
              icon={<IconClock />}
            />
          </div>

          <CtaCard
            to="/reports"
            title={t(lang, 'startReport')}
            desc={`${t(lang, 'scam')} . ${t(lang, 'fake')} . ${t(lang, 'msg')} . ${t(lang, 'story')}`}
            onClick={() => haptic('medium')}
          />

          <div className="grid two">
            <MenuCard
              to="/tools"
              tone="blue"
              title={t(lang, 'tools')}
              desc={`${t(lang, 'joinRequest')} / ${t(lang, 'aiAnalyze')}`}
              icon={<IconWrench />}
              onClick={() => haptic()}
            />
            {(me.can_use_accounts || me.is_admin) && (
              <MenuCard
                to="/accounts"
                tone="cyan"
                title={t(lang, 'accounts')}
                desc={t(lang, 'uploadSessions')}
                icon={<IconFolder />}
                onClick={() => haptic()}
              />
            )}
            <MenuCard
              to="/settings"
              tone="orange"
              title={t(lang, 'settings')}
              desc={`${t(lang, 'language')} / ${t(lang, 'credit')}`}
              icon={<IconGear />}
              onClick={() => haptic()}
            />
            <MenuCard
              to="/social"
              tone="green"
              title={t(lang, 'referral')}
              desc={t(lang, 'partners')}
              icon={<IconUserPlus />}
              onClick={() => haptic()}
            />
          </div>

          {me.is_admin && (
            <MenuCard
              to="/admin"
              tone="magenta"
              title={t(lang, 'admin')}
              desc={`${t(lang, 'users')} · ${t(lang, 'broadcast')} · ${t(lang, 'proxies')}`}
              icon={<IconGear />}
              onClick={() => haptic()}
            />
          )}
        </div>
      )}
    </div>
  )
}
