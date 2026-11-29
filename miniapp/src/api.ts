export type Me = {
  id: number
  first_name: string
  last_name: string
  username: string
  language: string
  has_access: boolean
  can_use_accounts: boolean
  is_admin: boolean
  is_partner: boolean
  plan: string
  normal: {
    active: boolean
    days_left: number
    expires_at: number
    max_accounts: number
  }
  plus: {
    active: boolean
    days_left: number
    expires_at: number
    max_accounts: number
  }
  accounts_count: number
  permissions: Record<string, boolean>
}

export type Job = {
  id: string
  type?: string
  uid?: number
  status: string
  result?: Record<string, unknown>
  created_at?: number
  updated_at?: number
}

function initData(): string {
  const tg = (window as unknown as { Telegram?: { WebApp?: { initData?: string } } })
    .Telegram?.WebApp
  return tg?.initData || ''
}

type ReqOpts = {
  method?: string
  body?: unknown
  form?: FormData
}

async function req<T = unknown>(path: string, opts: ReqOpts = {}): Promise<T> {
  const headers: Record<string, string> = {
    'X-Telegram-Init-Data': initData(),
  }
  let body: BodyInit | undefined
  if (opts.form) {
    body = opts.form
  } else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  let res: Response
  try {
    res = await fetch(path, {
      method: opts.method || 'GET',
      headers,
      body,
    })
  } catch {
    throw new Error('network_error')
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail || res.statusText || 'error'
    const msg = typeof detail === 'string' ? detail : JSON.stringify(detail)
    if (res.status === 401) throw new Error('auth_expired')
    throw new Error(msg)
  }
  return data as T
}

export async function waitJob(
  jobId: string,
  {
    timeoutMs = 180000,
    intervalMs = 1500,
  }: { timeoutMs?: number; intervalMs?: number } = {},
): Promise<Job> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const job = await api.job(jobId)
    if (job.status === 'done' || job.status === 'failed') return job
    await new Promise((r) => setTimeout(r, intervalMs))
  }
  throw new Error('job_timeout')
}

export const api = {
  me: () => req<Me>('/api/v1/me'),
  setLang: (language: string) =>
    req('/api/v1/settings/language', { method: 'PATCH', body: { language } }),
  accounts: () => req<{ items: Array<{ id: string; phone: string }> }>('/api/v1/accounts'),
  deleteAccount: (id: string) =>
    req(`/api/v1/accounts/${id}`, { method: 'DELETE' }),
  uploadSessions: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return req('/api/v1/accounts/upload', { method: 'POST', form })
  },
  activeReports: () => req<{ mine: unknown; items: unknown[] }>('/api/v1/reports/active'),
  startReport: (kind: string, body: Record<string, unknown>) =>
    req<{ job: Job }>(`/api/v1/reports/${kind}/start`, { method: 'POST', body }),
  stopReport: (target_uid?: number) =>
    req<{ ok: boolean; job?: Job }>(
      `/api/v1/reports/stop${target_uid ? `?target_uid=${target_uid}` : ''}`,
      { method: 'POST' },
    ),
  job: (id: string) => req<Job>(`/api/v1/jobs/${id}`),
  jobs: () => req<{ items: Job[] }>('/api/v1/jobs'),
  joinRequest: (invite: string, count: number) =>
    req<{ job: Job }>('/api/v1/join-requests', {
      method: 'POST',
      body: { invite, count },
    }),
  sendPv: (text: string, pool = 'mine') =>
    req<{ job: Job }>('/api/v1/send-pv', {
      method: 'POST',
      body: { text, pool },
    }),
  aiAnalyze: (target: string, pool = 'mine') =>
    req<{ job: Job }>('/api/v1/ai/analyze', {
      method: 'POST',
      body: { target, pool },
    }),
  referral: () => req('/api/v1/referral'),
  partners: () =>
    req<{ items: unknown[]; requests: unknown[] }>('/api/v1/partners'),
  partnerRequest: (partner_user_id: number) =>
    req('/api/v1/partners/request', {
      method: 'POST',
      body: { partner_user_id },
    }),
  adminStats: () => req('/api/v1/admin/stats'),
  adminUsers: (page = 0) => req(`/api/v1/admin/users?page=${page}`),
  adminDays: (user_id: number, days: number, mode: string) =>
    req('/api/v1/admin/users/days', {
      method: 'POST',
      body: { user_id, days, mode },
    }),
  adminDelUser: (user_id: number) =>
    req(`/api/v1/admin/users/${user_id}`, { method: 'DELETE' }),
  adminBroadcast: (text: string) =>
    req('/api/v1/admin/broadcast', { method: 'POST', body: { text } }),
  adminProxies: () => req('/api/v1/admin/proxies'),
  adminAddProxy: (line: string) =>
    req('/api/v1/admin/proxies', { method: 'POST', body: { line } }),
  adminFj: () => req('/api/v1/admin/force-join'),
  adminSetFj: (body: Record<string, unknown>) =>
    req('/api/v1/admin/force-join', { method: 'POST', body }),
  adminMiniUrl: () => req<{ url: string }>('/api/v1/admin/miniapp-url'),
  adminSetMiniUrl: (url: string) =>
    req('/api/v1/admin/miniapp-url', { method: 'POST', body: { url } }),
}
