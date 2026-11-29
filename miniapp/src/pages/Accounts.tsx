import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import { PageHeader } from '../ui'

export default function Accounts() {
  const { me, lang, refresh } = useApp()
  const [items, setItems] = useState<any[]>([])
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const errText = (e: unknown) => {
    const msg = e instanceof Error ? e.message : String(e || '')
    if (msg === 'auth_expired') return t(lang, 'authExpired')
    if (msg === 'network_error') return t(lang, 'networkError')
    return msg || t(lang, 'error')
  }

  const load = async () => {
    try {
      const data = await api.accounts()
      setItems(data.items || [])
    } catch (e: unknown) {
      setStatus(errText(e))
    }
  }

  useEffect(() => {
    if (me?.can_use_accounts || me?.is_admin) load()
  }, [me?.id, me?.can_use_accounts, me?.is_admin])

  if (!me?.has_access) {
    return <div className="banner">{t(lang, 'noAccess')}</div>
  }
  if (!me.can_use_accounts && !me.is_admin) {
    return <div className="banner">{t(lang, 'noAccess')}</div>
  }

  const onUpload = async (file: File) => {
    if (busy) return
    setBusy(true)
    setStatus('')
    try {
      const res: any = await api.uploadSessions(file)
      const c = res.counts || {}
      setStatus(
        `${t(lang, 'success')}: +${c.added || 0} / =${c.exists || 0} / x${c.failed || 0}`,
      )
      haptic('medium')
      await load()
      await refresh()
    } catch (e: unknown) {
      setStatus(errText(e))
    } finally {
      setBusy(false)
    }
  }

  const onDelete = async (id: string) => {
    if (busy) return
    setBusy(true)
    try {
      await api.deleteAccount(id)
      haptic()
      await load()
      await refresh()
    } catch (e: unknown) {
      setStatus(errText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'accounts')} tone="cyan" />

      <button
        className="btn primary"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
      >
        {t(lang, 'uploadSessions')}
      </button>
      <input
        ref={inputRef}
        type="file"
        accept=".session,.json,.zip,application/zip"
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) onUpload(f)
          e.target.value = ''
        }}
      />

      {status && (
        <div
          className={`banner ${
            status.startsWith(t(lang, 'success')) ? 'ok' : 'err'
          }`}
        >
          {status}
        </div>
      )}

      <div className="list">
        {items.length === 0 && (
          <div className="banner">{t(lang, 'empty')}</div>
        )}
        {items.map((a) => (
          <div className="row" key={a.id}>
            <div>
              <div>{a.phone || a.id}</div>
              <div className="meta">{a.id}</div>
            </div>
            <button
              className="btn danger"
              disabled={busy}
              onClick={() => onDelete(a.id)}
            >
              {t(lang, 'delete')}
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
