export function getTg() {
  return (window as any).Telegram?.WebApp as
    | {
        ready: () => void
        expand: () => void
        close: () => void
        HapticFeedback?: { impactOccurred: (s: string) => void }
        MainButton: {
          text: string
          show: () => void
          hide: () => void
          onClick: (cb: () => void) => void
          offClick: (cb: () => void) => void
          showProgress: (leaveActive?: boolean) => void
          hideProgress: () => void
          setText: (t: string) => void
          enable: () => void
          disable: () => void
        }
        themeParams: Record<string, string>
        colorScheme: string
        initData: string
        initDataUnsafe: any
        openTelegramLink: (url: string) => void
        showAlert: (msg: string) => void
      }
    | undefined
}

export function bootTg() {
  const tg = getTg()
  if (!tg) return
  tg.ready()
  try {
    tg.expand()
  } catch {

  }
}

export function haptic(kind: 'light' | 'medium' | 'heavy' = 'light') {
  try {
    getTg()?.HapticFeedback?.impactOccurred(kind)
  } catch {

  }
}
