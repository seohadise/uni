import { useState } from 'react'
import { api, waitJob } from '../api'
import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import { PageHeader, Panel } from '../ui'

function errText(lang: 'fa' | 'ar' | 'en', e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e || '')
  if (msg === 'auth_expired') return t(lang, 'authExpired')
  if (msg === 'network_error') return t(lang, 'networkError')
  if (msg === 'job_timeout') return t(lang, 'jobTimeout')
  return msg || t(lang, 'error')
}

export default function Tools() {
  const { me, lang } = useApp()
  const [tab, setTab] = useState<'join' | 'pv' | 'ai'>('join')
  const [invite, setInvite] = useState('')
  const [count, setCount] = useState(20)
  const [text, setText] = useState('')
  const [target, setTarget] = useState('')
  const [msg, setMsg] = useState('')
  const [msgOk, setMsgOk] = useState(false)
  const [busy, setBusy] = useState(false)

  if (!me?.has_access) {
    return <div className="banner">{t(lang, 'noAccess')}</div>
  }

  const runJob = async (fn: () => Promise<{ job: { id: string } }>) => {
    if (busy) return
    setBusy(true)
    setMsg('')
    setMsgOk(false)
    try {
      const res = await fn()
      setMsgOk(true)
      setMsg(t(lang, 'queued'))
      const final = await waitJob(res.job.id)
      if (final.status === 'done') {
        setMsgOk(true)
        setMsg(t(lang, 'success'))
        haptic('medium')
      } else {
        setMsgOk(false)
        setMsg(
          `${t(lang, 'jobFailed')}: ${
            (final.result as { error?: string })?.error ||
            JSON.stringify(final.result || {})
          }`,
        )
      }
    } catch (e: unknown) {
      setMsgOk(false)
      setMsg(errText(lang, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'tools')} tone="cyan" />
      <div className="chips">
        <button
          className={`chip ${tab === 'join' ? 'on' : ''}`}
          onClick={() => setTab('join')}
        >
          {t(lang, 'joinRequest')}
        </button>
        <button
          className={`chip ${tab === 'pv' ? 'on' : ''}`}
          onClick={() => setTab('pv')}
        >
          {t(lang, 'sendPv')}
        </button>
        <button
          className={`chip ${tab === 'ai' ? 'on' : ''}`}
          onClick={() => setTab('ai')}
        >
          {t(lang, 'aiAnalyze')}
        </button>
      </div>

      <Panel className="stack">
        {tab === 'join' && (
          <>
            <div className="field">
              <label>{t(lang, 'invite')}</label>
              <input
                value={invite}
                onChange={(e) => setInvite(e.target.value)}
                placeholder="t.me/+..."
              />
            </div>
            <div className="field">
              <label>N</label>
              <input
                type="number"
                value={count}
                onChange={(e) => setCount(Number(e.target.value) || 1)}
              />
            </div>
            <button
              className="btn primary"
              disabled={busy || !invite.trim()}
              onClick={() => runJob(() => api.joinRequest(invite, count))}
            >
              {busy ? t(lang, 'jobRunning') : t(lang, 'submit')}
            </button>
          </>
        )}

        {tab === 'pv' && (
          <>
            <div className="field">
              <label>{t(lang, 'sendPv')}</label>
              <textarea
                rows={5}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </div>
            <button
              className="btn primary"
              disabled={busy || !text.trim()}
              onClick={() => runJob(() => api.sendPv(text))}
            >
              {busy ? t(lang, 'jobRunning') : t(lang, 'submit')}
            </button>
          </>
        )}

        {tab === 'ai' && (
          <>
            <div className="field">
              <label>{t(lang, 'target')}</label>
              <input
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder="@channel"
              />
            </div>
            <button
              className="btn primary"
              disabled={busy || !target.trim()}
              onClick={() => runJob(() => api.aiAnalyze(target))}
            >
              {busy ? t(lang, 'jobRunning') : t(lang, 'submit')}
            </button>
          </>
        )}
      </Panel>

      {msg && (
        <div className={`banner ${msgOk ? 'ok' : 'err'}`}>{msg}</div>
      )}
    </div>
  )
}
