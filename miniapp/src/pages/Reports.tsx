import { useEffect, useState } from 'react'
import { api, waitJob } from '../api'
import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import { PageHeader } from '../ui'

const KINDS = ['scam', 'fake', 'msg', 'story', 'bot', 'profile'] as const
const DESTS = ['pub_channel', 'prv_channel', 'pub_group', 'prv_group'] as const
const LAST_JOB_KEY = 'miniapp:lastReportJob'

const REASONS = [
  'scam',
  'fake',
  'spam',
  'violence',
  'pornography',
  'child_abuse',
  'illegal_drugs',
  'personal_details',
  'copyright',
  'other',
] as const

type Reason = (typeof REASONS)[number]

const REASON_LABELS: Record<Reason, Record<'fa' | 'ar' | 'en', string>> = {
  scam: { fa: 'کلاهبرداری', ar: 'احتيال', en: 'Scam / fraud' },
  fake: { fa: 'جعل هویت', ar: 'انتحال الهوية', en: 'Fake / impersonation' },
  spam: { fa: 'اسپم', ar: 'رسائل مزعجة', en: 'Spam' },
  violence: { fa: 'خشونت', ar: 'عنف', en: 'Violence' },
  pornography: { fa: 'محتوای بزرگسال', ar: 'محتوى للبالغين', en: 'Pornography' },
  child_abuse: { fa: 'آزار کودکان', ar: 'إساءة للأطفال', en: 'Child abuse' },
  illegal_drugs: { fa: 'مواد مخدر', ar: 'مخدرات', en: 'Illegal drugs' },
  personal_details: {
    fa: 'اطلاعات شخصی',
    ar: 'بيانات شخصية',
    en: 'Personal details',
  },
  copyright: { fa: 'کپی‌رایت', ar: 'حقوق النشر', en: 'Copyright' },
  other: { fa: 'سایر موارد', ar: 'أخرى', en: 'Other' },
}

function defaultReason(kind: (typeof KINDS)[number]): Reason {
  if (kind === 'scam') return 'scam'
  if (kind === 'fake') return 'fake'
  return 'other'
}

function parseIds(raw: string): number[] {
  return raw
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .map((s) => Number(s))
    .filter((n) => Number.isFinite(n) && n > 0)
}

function errText(lang: 'fa' | 'ar' | 'en', e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e || '')
  if (msg === 'auth_expired') return t(lang, 'authExpired')
  if (msg === 'network_error') return t(lang, 'networkError')
  if (msg === 'job_timeout') return t(lang, 'jobTimeout')
  return msg || t(lang, 'error')
}

export default function Reports() {
  const { me, lang } = useApp()
  const [kind, setKind] = useState<(typeof KINDS)[number]>('scam')
  const [step, setStep] = useState(0)
  const [dest, setDest] = useState<(typeof DESTS)[number]>('pub_channel')
  const [target, setTarget] = useState('')
  const [invite, setInvite] = useState('')
  const [reason, setReason] = useState<Reason>('scam')
  const [pool, setPool] = useState<'mine' | 'all'>('mine')
  const [runMode, setRunMode] = useState<'loop' | 'fixed'>('loop')
  const [fixedCount, setFixedCount] = useState(50)
  const [messageIds, setMessageIds] = useState('')
  const [storyIds, setStoryIds] = useState('')
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [msgOk, setMsgOk] = useState(false)
  const [active, setActive] = useState<any>(null)

  const refreshActive = async () => {
    try {
      const data = await api.activeReports()
      setActive(data.mine)
    } catch {
    }
  }

  useEffect(() => {
    refreshActive()
    const id = setInterval(refreshActive, 4000)
    return () => clearInterval(id)
  }, [])

  useEffect(() => {
    const saved = localStorage.getItem(LAST_JOB_KEY)
    if (!saved) return
    ;(async () => {
      try {
        const job = await api.job(saved)
        if (job.status === 'queued' || job.status === 'running') {
          setBusy(true)
          setMsgOk(true)
          setMsg(t(lang, 'jobRunning'))
          const final = await waitJob(saved)
          localStorage.removeItem(LAST_JOB_KEY)
          setMsgOk(final.status === 'done')
          setMsg(
            final.status === 'done'
              ? t(lang, 'success')
              : `${t(lang, 'jobFailed')}: ${JSON.stringify(final.result || {})}`,
          )
          await refreshActive()
        } else {
          localStorage.removeItem(LAST_JOB_KEY)
        }
      } catch {
        localStorage.removeItem(LAST_JOB_KEY)
      } finally {
        setBusy(false)
      }
    })()
  }, [lang])

  if (!me?.has_access) {
    return <div className="banner">{t(lang, 'noAccess')}</div>
  }

  const needsInvite = dest.startsWith('prv_')
  const showMsgIds = kind === 'msg' || kind === 'scam' || kind === 'fake'
  const showStoryIds = kind === 'story'
  const stepOneReady =
    !!target.trim() &&
    (!needsInvite || !!invite.trim()) &&
    (!showMsgIds || parseIds(messageIds).length > 0) &&
    (!showStoryIds || parseIds(storyIds).length > 0)
  const destLabel = (d: (typeof DESTS)[number]) => {
    const map = {
      pub_channel: 'pubChannel',
      prv_channel: 'prvChannel',
      pub_group: 'pubGroup',
      prv_group: 'prvGroup',
    } as const
    return t(lang, map[d])
  }

  const onStart = async () => {
    if (busy) return
    setBusy(true)
    setMsg('')
    setMsgOk(false)
    try {
      const { job } = await api.startReport(kind, {
        target,
        dest_kind: dest,
        invite,
        reason,
        comment,
        pool: me.is_admin ? pool : 'mine',
        run_mode: runMode,
        fixed_count: fixedCount,
        message_ids: showMsgIds ? parseIds(messageIds) : [],
        story_ids: showStoryIds ? parseIds(storyIds) : [],
      })
      localStorage.setItem(LAST_JOB_KEY, job.id)
      setMsgOk(true)
      setMsg(t(lang, 'queued'))
      haptic('medium')
      const final = await waitJob(job.id)
      localStorage.removeItem(LAST_JOB_KEY)
      if (final.status === 'done') {
        setMsgOk(true)
        setMsg(t(lang, 'success'))
        setStep(0)
      } else {
        setMsgOk(false)
        setMsg(
          `${t(lang, 'jobFailed')}: ${
            (final.result as any)?.error || JSON.stringify(final.result || {})
          }`,
        )
      }
      await refreshActive()
    } catch (e: any) {
      setMsgOk(false)
      setMsg(errText(lang, e))
    } finally {
      setBusy(false)
    }
  }

  const onStop = async () => {
    if (busy) return
    setBusy(true)
    try {
      await api.stopReport()
      haptic('heavy')
      await refreshActive()
    } catch (e: any) {
      setMsgOk(false)
      setMsg(errText(lang, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'reports')} tone="magenta" />

      {active?.active && (
        <div className="tile accent stack">
          <strong>{t(lang, 'activeReport')}</strong>
          <span className="muted">
            {active.mode} · ok {active.ok} / fail {active.fail}
          </span>
          <div className="progress">
            <i
              style={{
                width: `${Math.min(
                  100,
                  active.total
                    ? ((active.ok + active.fail) / active.total) * 100
                    : 15,
                )}%`,
              }}
            />
          </div>
          <button className="btn danger" disabled={busy} onClick={onStop}>
            {t(lang, 'stop')}
          </button>
        </div>
      )}

      {step === 0 && (
        <>
          <label className="muted">{t(lang, 'reports')}</label>
          <div className="chips">
            {KINDS.map((k) => (
              <button
                key={k}
                className={`chip ${kind === k ? 'on' : ''}`}
                onClick={() => {
                  setKind(k)
                  setReason(defaultReason(k))
                  haptic()
                }}
              >
                {t(lang, k)}
              </button>
            ))}
          </div>
          <button className="btn primary" disabled={busy} onClick={() => setStep(1)}>
            {t(lang, 'next')}
          </button>
        </>
      )}

      {step === 1 && (
        <>
          <label className="muted">{t(lang, 'destKind')}</label>
          <div className="chips">
            {DESTS.map((d) => (
              <button
                key={d}
                className={`chip ${dest === d ? 'on' : ''}`}
                onClick={() => setDest(d)}
              >
                {destLabel(d)}
              </button>
            ))}
          </div>
          <div className="field">
            <label>{t(lang, 'target')}</label>
            <input
              value={target}
              onChange={(e) => setTarget(e.target.value)}
              placeholder="@channel / t.me/..."
            />
          </div>
          {needsInvite && (
            <div className="field">
              <label>{t(lang, 'invite')}</label>
              <input
                value={invite}
                onChange={(e) => setInvite(e.target.value)}
                placeholder="t.me/+..."
              />
            </div>
          )}
          {showMsgIds && (
            <div className="field">
              <label>{t(lang, 'messageIds')}</label>
              <input
                value={messageIds}
                onChange={(e) => setMessageIds(e.target.value)}
                placeholder="123, 456"
                inputMode="numeric"
              />
            </div>
          )}
          {showStoryIds && (
            <div className="field">
              <label>{t(lang, 'storyIds')}</label>
              <input
                value={storyIds}
                onChange={(e) => setStoryIds(e.target.value)}
                placeholder="12, 34"
                inputMode="numeric"
              />
            </div>
          )}
          <div className="grid two">
            <button className="btn ghost" disabled={busy} onClick={() => setStep(0)}>
              {t(lang, 'back')}
            </button>
            <button
              className="btn primary"
              disabled={busy || !stepOneReady}
              onClick={() => setStep(2)}
            >
              {t(lang, 'next')}
            </button>
          </div>
        </>
      )}

      {step === 2 && (
        <>
          <div className="field">
            <label htmlFor="report-reason">{t(lang, 'reason')}</label>
            <select
              id="report-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value as Reason)}
            >
              {REASONS.map((r) => (
                <option key={r} value={r}>
                  {REASON_LABELS[r][lang]}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>{t(lang, 'commentOptional')}</label>
            <textarea
              rows={3}
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
          </div>
          <label className="muted">{t(lang, 'pool')}</label>
          <div className="chips">
            <button
              className={`chip ${pool === 'mine' ? 'on' : ''}`}
              onClick={() => setPool('mine')}
            >
              {t(lang, 'poolMine')}
            </button>
            {me.is_admin && (
              <button
                className={`chip ${pool === 'all' ? 'on' : ''}`}
                onClick={() => setPool('all')}
              >
                {t(lang, 'poolAll')}
              </button>
            )}
          </div>
          <label className="muted">{t(lang, 'runMode')}</label>
          <div className="chips">
            <button
              className={`chip ${runMode === 'loop' ? 'on' : ''}`}
              onClick={() => setRunMode('loop')}
            >
              {t(lang, 'runLoop')}
            </button>
            <button
              className={`chip ${runMode === 'fixed' ? 'on' : ''}`}
              onClick={() => setRunMode('fixed')}
            >
              {t(lang, 'runFixed')}
            </button>
          </div>
          {runMode === 'fixed' && (
            <div className="field">
              <label>N</label>
              <input
                type="number"
                value={fixedCount}
                onChange={(e) => setFixedCount(Number(e.target.value) || 0)}
              />
            </div>
          )}
          <div className="grid two">
            <button className="btn ghost" disabled={busy} onClick={() => setStep(1)}>
              {t(lang, 'back')}
            </button>
            <button className="btn primary" disabled={busy} onClick={onStart}>
              {busy ? t(lang, 'jobRunning') : t(lang, 'startReport')}
            </button>
          </div>
        </>
      )}

      {msg && (
        <div className={`banner ${msgOk ? 'ok' : 'err'}`}>{msg}</div>
      )}
    </div>
  )
}
