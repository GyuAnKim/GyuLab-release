import type {
  ActivityEvent,
  LogEntry,
  MetricPoint,
  ServiceHealth,
  SystemAlert,
  TimeRange,
} from '@/types/domain'

import { request as req } from '@/api/http'

export interface SecurityCheck {
  name: string
  status: ServiceHealth
  detail: string
}

export interface WebhookConfig {
  slackEnabled: boolean
  configured: boolean
  webhookUrlMasked: string
  lastSentAt: string | null
  lastTestAt: string | null
  lastError: string | null
}

export const systemApi = {
  getMetrics: (range: TimeRange) =>
    req<MetricPoint[]>(`/monitoring/metrics?range=${encodeURIComponent(range)}`),

  listLogs: (params?: { level?: string; service?: string; q?: string }) => {
    const sp = new URLSearchParams()
    if (params?.level && params.level !== 'ALL') sp.set('level', params.level)
    if (params?.service && params.service !== 'ALL') sp.set('service', params.service)
    if (params?.q) sp.set('q', params.q)
    const qs = sp.toString()
    return req<LogEntry[]>(`/logs${qs ? `?${qs}` : ''}`)
  },

  listNotifications: () => req<SystemAlert[]>('/notifications'),
  acknowledgeNotification: (id: string) =>
    req<SystemAlert>(`/notifications/${encodeURIComponent(id)}/acknowledge`, { method: 'POST' }),
  acknowledgeAllNotifications: () =>
    req<{ acknowledged: number }>('/notifications/acknowledge-all', { method: 'POST' }),

  listSecurityChecks: () => req<SecurityCheck[]>('/security/checks'),

  listAuditLogs: () => req<ActivityEvent[]>('/audit-logs'),

  getWebhooks: () => req<WebhookConfig>('/settings/webhooks'),
  updateWebhooks: (config: { slackEnabled: boolean; webhookUrl: string; remove: boolean; password: string }) =>
    req<WebhookConfig>('/settings/webhooks', { method: 'PUT', body: JSON.stringify(config) }),
  testWebhooks: () => req<{ sent: boolean }>('/settings/webhooks/test', { method: 'POST' }),
}
