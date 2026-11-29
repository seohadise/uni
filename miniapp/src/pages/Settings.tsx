import { useState } from 'react'
import { api } from '../api'
import { useApp } from '../AppContext'
import { t, type Lang } from '../i18n'
import { haptic } from '../tg'
import { PageHeader } from '../ui'

export default function Settings() {
  const { me, lang, setLangLocal, refresh } = useApp()
  const [msg, setMsg] = useState('')

  const changeLang = async (l: Lang) => {
    try {
      await api.setLang(l)
      setLangLocal(l)
      haptic()
      await refresh()
      setMsg(t(l, 'success'))
    } catch (e: any) {
      setMsg(e.message || t(lang, 'error'))
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'settings')} tone="orange" />

      <div className="tile stack">
        <h3>{t(lang, 'language')}</h3>
        <div className="chips">
          {(['fa', 'ar', 'en'] as Lang[]).map((l) => (
            <button
              key={l}
              className={`chip ${lang === l ? 'on' : ''}`}
              onClick={() => changeLang(l)}
            >
              {l.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="tile stack">
        <h3>{t(lang, 'credit')}</h3>
        {me && (
          <>
            <div className="row">
              <div>
                <div>{t(lang, 'normalSub')}</div>
                <div className="meta">
                  {me.normal.active ? t(lang, 'active') : t(lang, 'inactive')} ·{' '}
                  {me.normal.days_left} {t(lang, 'daysLeft')}
                </div>
              </div>
            </div>
            <div className="row">
              <div>
                <div>{t(lang, 'plusSub')}</div>
                <div className="meta">
                  {me.plus.active ? t(lang, 'active') : t(lang, 'inactive')} ·{' '}
                  {me.plus.days_left} {t(lang, 'daysLeft')}
                </div>
              </div>
            </div>
            <div className="row">
              <div>
                <div>{t(lang, 'accountsCount')}</div>
                <div className="meta">{me.accounts_count}</div>
              </div>
            </div>
          </>
        )}
      </div>

      {msg && <div className="banner ok">{msg}</div>}
    </div>
  )
}
