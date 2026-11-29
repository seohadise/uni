import { useEffect, useState } from 'react'
import { api } from '../api'
import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import { PageHeader } from '../ui'

type Tab = 'stats' | 'users' | 'broadcast' | 'proxies' | 'fj' | 'mini'

export default function Admin() {
  const { me, lang } = useApp()
  const [tab, setTab] = useState<Tab>('stats')
  const [stats, setStats] = useState<any>(null)
  const [users, setUsers] = useState<any>({ items: [], total: 0, page: 0 })
  const [broadcast, setBroadcast] = useState('')
  const [proxyLine, setProxyLine] = useState('')
  const [proxies, setProxies] = useState<any>({ items: [], count: 0 })
  const [fj, setFj] = useState<any>(null)
  const [miniUrl, setMiniUrl] = useState('')
  const [daysUser, setDaysUser] = useState('')
  const [daysVal, setDaysVal] = useState('30')
  const [msg, setMsg] = useState('')
  const [msgOk, setMsgOk] = useState(false)
  const [busy, setBusy] = useState(false)

  const flash = (m: string, ok = true) => {
    setMsg(m)
    setMsgOk(ok)
    haptic('medium')
  }

  const loadStats = async () => setStats(await api.adminStats())
  const loadUsers = async (page = 0) => setUsers(await api.adminUsers(page))
  const loadProxies = async () => setProxies(await api.adminProxies())
  const loadFj = async () => setFj(await api.adminFj())
  const loadMini = async () => {
    const r = await api.adminMiniUrl()
    setMiniUrl(r.url || '')
  }

  const isAdmin = !!me?.is_admin

  useEffect(() => {
    if (!isAdmin) return
    ;(async () => {
      try {
        if (tab === 'stats') await loadStats()
        if (tab === 'users') await loadUsers()
        if (tab === 'proxies') await loadProxies()
        if (tab === 'fj') await loadFj()
        if (tab === 'mini') await loadMini()
      } catch (e: any) {
        flash(e.message || t(lang, 'error'), false)
      }
    })()
  }, [tab, isAdmin, lang])

  if (!isAdmin) {
    return <div className="banner err">{t(lang, 'noAccess')}</div>
  }

  const run = async (fn: () => Promise<any>) => {
    setBusy(true)
    try {
      await fn()
      flash(t(lang, 'success'), true)
    } catch (e: any) {
      flash(e.message || t(lang, 'error'), false)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'admin')} tone="magenta" />
      <div className="admin-nav">
        {(
          [
            ['stats', 'stats'],
            ['users', 'users'],
            ['broadcast', 'broadcast'],
            ['proxies', 'proxies'],
            ['fj', 'forceJoin'],
            ['mini', 'miniUrl'],
          ] as [Tab, any][]
        ).map(([k, label]) => (
          <button
            key={k}
            className={`chip ${tab === k ? 'on' : ''}`}
            onClick={() => setTab(k)}
          >
            {t(lang, label)}
          </button>
        ))}
      </div>

      {tab === 'stats' && stats && (
        <div className="grid two">
          <div className="tile stat">
            <b>{stats.subs}</b>
            <span>{t(lang, 'users')}</span>
          </div>
          <div className="tile stat">
            <b>{stats.accounts}</b>
            <span>{t(lang, 'accounts')}</span>
          </div>
          <div className="tile stat">
            <b>{stats.active_reports}</b>
            <span>{t(lang, 'activeReport')}</span>
          </div>
          <div className="tile stat">
            <b>{stats.admins}</b>
            <span>{t(lang, 'admin')}</span>
          </div>
        </div>
      )}

      {tab === 'users' && (
        <div className="stack">
          <div className="field">
            <label>User ID</label>
            <input
              value={daysUser}
              onChange={(e) => setDaysUser(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Days</label>
            <input
              value={daysVal}
              onChange={(e) => setDaysVal(e.target.value)}
            />
          </div>
          <div className="grid two">
            <button
              className="btn primary"
              disabled={busy}
              onClick={() =>
                run(() =>
                  api.adminDays(Number(daysUser), Number(daysVal), 'extend'),
                )
              }
            >
              Extend
            </button>
            <button
              className="btn"
              disabled={busy}
              onClick={() =>
                run(() =>
                  api.adminDays(Number(daysUser), Number(daysVal), 'set'),
                )
              }
            >
              Set
            </button>
          </div>
          <div className="list">
            {(users.items || []).map((u: any) => (
              <div className="row" key={u.user_id}>
                <div>
                  <div>{u.user_id}</div>
                  <div className="meta">
                    {u.days_left}d · {u.note || '—'}
                  </div>
                </div>
                <button
                  className="btn danger"
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      await api.adminDelUser(u.user_id)
                      await loadUsers(users.page || 0)
                    })
                  }
                >
                  {t(lang, 'delete')}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'broadcast' && (
        <div className="stack">
          <div className="field">
            <label>{t(lang, 'broadcast')}</label>
            <textarea
              rows={6}
              value={broadcast}
              onChange={(e) => setBroadcast(e.target.value)}
            />
          </div>
          <button
            className="btn primary"
            disabled={busy || !broadcast.trim()}
            onClick={() => run(() => api.adminBroadcast(broadcast))}
          >
            {t(lang, 'submit')}
          </button>
        </div>
      )}

      {tab === 'proxies' && (
        <div className="stack">
          <div className="banner">
            {t(lang, 'proxies')}: {proxies.count || 0}
          </div>
          <div className="field">
            <label>ip:port[:user:pass] / mtproto link</label>
            <input
              value={proxyLine}
              onChange={(e) => setProxyLine(e.target.value)}
            />
          </div>
          <button
            className="btn primary"
            disabled={busy || !proxyLine.trim()}
            onClick={() =>
              run(async () => {
                await api.adminAddProxy(proxyLine)
                setProxyLine('')
                await loadProxies()
              })
            }
          >
            {t(lang, 'save')}
          </button>
        </div>
      )}

      {tab === 'fj' && (
        <div className="stack">
          <pre className="banner" style={{ whiteSpace: 'pre-wrap' }}>
            {JSON.stringify(fj?.value ?? fj, null, 2)}
          </pre>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await api.adminSetFj({ enabled: true })
                await loadFj()
              })
            }
          >
            Enable
          </button>
          <button
            className="btn danger"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await api.adminSetFj({ enabled: false })
                await loadFj()
              })
            }
          >
            Disable
          </button>
        </div>
      )}

      {tab === 'mini' && (
        <div className="stack">
          <div className="field">
            <label>{t(lang, 'miniUrl')}</label>
            <input
              value={miniUrl}
              onChange={(e) => setMiniUrl(e.target.value)}
              placeholder="https://..."
            />
          </div>
          <button
            className="btn primary"
            disabled={busy}
            onClick={() => run(() => api.adminSetMiniUrl(miniUrl))}
          >
            {t(lang, 'save')}
          </button>
        </div>
      )}

      {msg && <div className={`banner ${msgOk ? 'ok' : 'err'}`}>{msg}</div>}
    </div>
  )
}
