import type { ApiResponse } from '@/types/domain'
import { useAuthStore } from '@/stores/auth-store'

export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

interface JobResult<T> {
  id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'needs_attention'
  result: T | null
  error: string | null
}

async function readResponse<T>(response: Response, path: string): Promise<T> {
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const payload = await response.json() as { error?: string }
      if (payload.error) message = payload.error
    } catch { /* use HTTP status */ }
    const reauthenticationFailed = (path.includes('/workspace/') || path.includes('/profiles/') || path.includes('/remote-databases/') || path === '/settings/webhooks') && message === 'Re-authentication failed'
    if (response.status === 401 && !path.startsWith('/auth/') && !path.endsWith('/credentials/reveal') && !reauthenticationFailed) {
      useAuthStore.getState().markExpired()
    }
    throw new Error(message)
  }
  return ((await response.json()) as ApiResponse<T>).data
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? 'GET').toUpperCase()
  const headers = new Headers(init?.headers)
  headers.set('Content-Type', 'application/json')
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = useAuthStore.getState().session?.csrfToken
    if (csrf) headers.set('X-CSRF-Token', csrf)
    headers.set('Idempotency-Key', crypto.randomUUID())
  }
  const response = await fetch(`${API_BASE}${path}`, { ...init, credentials: 'include', headers })
  if (response.status !== 202) return readResponse<T>(response, path)
  let job = await readResponse<JobResult<T>>(response, path)
  const deadline = Date.now() + 30 * 60 * 1000
  while (job.status === 'queued' || job.status === 'running') {
    if (Date.now() > deadline) throw new Error(`Job ${job.id} continues on the server. Refresh its resource later.`)
    await new Promise((resolve) => window.setTimeout(resolve, 1500))
    job = await readResponse<JobResult<T>>(await fetch(`${API_BASE}/jobs/${encodeURIComponent(job.id)}`, { credentials: 'include' }), '/jobs')
  }
  if (job.status !== 'succeeded' || job.result === null) throw new Error(job.error ?? `Management job ${job.status}`)
  return job.result
}

export async function uploadBinary<T>(path: string, file: Blob, contentType = 'application/gzip'): Promise<T> {
  const headers = new Headers({ 'Content-Type': contentType })
  const csrf = useAuthStore.getState().session?.csrfToken
  if (csrf) headers.set('X-CSRF-Token', csrf)
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers,
    body: file,
  })
  return readResponse<T>(response, path)
}
