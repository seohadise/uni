import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { api, type Me } from './api'
import { isRtl, type Lang } from './i18n'
import { bootTg } from './tg'

type Ctx = {
  me: Me | null
  loading: boolean
  error: string
  lang: Lang
  refresh: () => Promise<void>
  setLangLocal: (l: Lang) => void
}

const C = createContext<Ctx | null>(null)

export function AppProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [lang, setLang] = useState<Lang>('fa')

  const refresh = useCallback(async () => {
    setError('')
    try {
      const data = await api.me()
      setMe(data)
      const l = (data.language as Lang) || 'fa'
      setLang(l)
      document.documentElement.lang = l
      document.documentElement.dir = isRtl(l) ? 'rtl' : 'ltr'
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e || '')
      if (msg === 'auth_expired') setError('auth_expired')
      else if (msg === 'network_error') setError('network_error')
      else setError(msg || 'auth_failed')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    bootTg()
    refresh()
  }, [refresh])

  const setLangLocal = (l: Lang) => {
    setLang(l)
    document.documentElement.lang = l
    document.documentElement.dir = isRtl(l) ? 'rtl' : 'ltr'
  }

  const value = useMemo(
    () => ({ me, loading, error, lang, refresh, setLangLocal }),
    [me, loading, error, lang, refresh],
  )

  return <C.Provider value={value}>{children}</C.Provider>
}

export function useApp() {
  const v = useContext(C)
  if (!v) throw new Error('AppProvider missing')
  return v
}
