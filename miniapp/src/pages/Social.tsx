import { useEffect, useState } from 'react'
import { api } from '../api'
import { useApp } from '../AppContext'
import { t } from '../i18n'
import { haptic } from '../tg'
import { PageHeader } from '../ui'

export default function Social() {
  const { me, lang } = useApp()
  const [ref, setRef] = useState<any>(null)
  const [partners, setPartners] = useState<any>({ items: [], requests: [] })
  const [partnerId, setPartnerId] = useState('')
  const [msg, setMsg] = useState('')
  const [msgOk, setMsgOk] = useState(false)

  const flash = (text: string, ok: boolean) => {
    setMsg(text)
    setMsgOk(ok)
  }

  const partnerIdNum = Number(partnerId.trim())
  const partnerIdValid =
    /^\d+$/.test(partnerId.trim()) && Number.isSafeInteger(partnerIdNum) && partnerIdNum > 0

  useEffect(() => {
    ;(async () => {
      try {
        setRef(await api.referral())
        if (me?.has_access) setPartners(await api.partners())
      } catch (e: any) {
        flash(e.message || t(lang, 'error'), false)
      }
    })()
  }, [me?.id, me?.has_access, lang])

  const copy = async () => {
    if (!ref?.link) return
    try {
      await navigator.clipboard.writeText(ref.link)
      haptic()
      flash(t(lang, 'success'), true)
    } catch {
      flash(ref.link, true)
    }
  }

  const requestPartner = async () => {
    if (!partnerIdValid) {
      flash(t(lang, 'error'), false)
      return
    }
    try {
      await api.partnerRequest(partnerIdNum)
      haptic('medium')
      flash(t(lang, 'success'), true)
      setPartnerId('')
      setPartners(await api.partners())
    } catch (e: any) {
      flash(e.message || t(lang, 'error'), false)
    }
  }

  return (
    <div className="fade stack">
      <PageHeader title={t(lang, 'referral')} tone="green" />

      <div className="tile stack">
        <h3>{t(lang, 'referral')}</h3>
        {ref ? (
          <>
            <div className="grid two">
              <div className="stat">
                <b>{ref.invited}</b>
                <span>{t(lang, 'invited')}</span>
              </div>
              <div className="stat">
                <b>{ref.rewards_claimed}</b>
                <span>{t(lang, 'rewards')}</span>
              </div>
            </div>
            <div className="banner">{ref.link}</div>
            <button className="btn primary" onClick={copy}>
              {t(lang, 'copy')}
            </button>
          </>
        ) : (
          <p className="muted">{t(lang, 'loading')}</p>
        )}
      </div>

      {me?.has_access && (
        <div className="tile stack">
          <h3>{t(lang, 'partners')}</h3>
          <div className="field">
            <label htmlFor="partner-id">User ID</label>
            <input
              id="partner-id"
              value={partnerId}
              inputMode="numeric"
              onChange={(e) => setPartnerId(e.target.value)}
            />
          </div>
          <button
            className="btn"
            disabled={!partnerIdValid}
            onClick={requestPartner}
          >
            {t(lang, 'submit')}
          </button>
          <div className="list">
            {(partners.items || []).length === 0 && (
              <div className="muted">{t(lang, 'empty')}</div>
            )}
            {(partners.items || []).map((p: any) => (
              <div className="row" key={p.id || p.partner_user_id}>
                <div>
                  <div>{p.partner_user_id}</div>
                  <div className="meta">owner {p.owner_user_id}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {msg && <div className={`banner ${msgOk ? 'ok' : 'err'}`}>{msg}</div>}
    </div>
  )
}
