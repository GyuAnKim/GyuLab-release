import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, Loader2, Send } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { systemApi } from '@/api/system-client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { formatTimestamp } from '@/lib/utils'

export function SlackAlertSettings() {
  const qc = useQueryClient()
  const query = useQuery({ queryKey: ['slack-alert-settings'], queryFn: systemApi.getWebhooks, retry: false })
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null)
  const [url, setUrl] = useState('')
  const [password, setPassword] = useState('')
  const [remove, setRemove] = useState(false)
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const config = query.data
  const enabled = !remove && (enabledDraft ?? config?.slackEnabled ?? false)
  const changed = remove || Boolean(url.trim()) || enabled !== (config?.slackEnabled ?? false)
  const validUrl = !url.trim() || /^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/.test(url.trim())
  const canSave = Boolean(config && changed && password && validUrl && (!enabled || url.trim() || config.configured) && !busy)

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canSave) return
    setBusy('save')
    try {
      const updated = await systemApi.updateWebhooks({ slackEnabled: enabled, webhookUrl: url.trim(), remove, password })
      qc.setQueryData(['slack-alert-settings'], updated)
      setEnabledDraft(null)
      setRemove(false)
      setUrl('')
      toast.success('Slack alert settings saved')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not save Slack settings')
    } finally {
      setPassword('')
      setBusy(null)
    }
  }

  async function test() {
    if (busy || !config?.configured || changed) return
    setBusy('test')
    try {
      const result = await systemApi.testWebhooks()
      if (result.sent) toast.success('Slack acknowledged the test alert')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Test alert failed')
    } finally {
      await query.refetch()
      setBusy(null)
    }
  }

  return (
    <Card>
      <CardHeader className="flex-wrap">
        <CardTitle className="flex items-center gap-2"><Bell className="h-4 w-4 text-muted-foreground" /> Slack Alerts</CardTitle>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">Service health · Storage policy · CRL expiry</Badge>
          <Badge variant={config?.slackEnabled ? 'healthy' : 'outline'}>{config?.slackEnabled ? 'Enabled' : 'Disabled'}</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {query.isLoading ? <p className="text-muted-foreground">Loading Slack configuration…</p> : query.isError || !config ? (
          <div className="flex items-center justify-between gap-3 text-status-danger"><span>{query.error?.message ?? 'Settings unavailable'}</span><Button variant="outline" size="sm" onClick={() => void query.refetch()}>Retry</Button></div>
        ) : (
          <form className="space-y-4" onSubmit={save}>
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface p-3">
              <div className="space-y-1 min-w-0">
                <p className="font-medium">Slack Incoming Webhook</p>
                <p className="text-xs text-muted-foreground break-all font-mono">{config.configured ? config.webhookUrlMasked : 'No Slack destination configured'}</p>
              </div>
              <label className="flex items-center gap-2 text-sm cursor-pointer">
                <input type="checkbox" checked={enabled} disabled={remove || Boolean(busy)} onChange={(e) => setEnabledDraft(e.target.checked)} className="accent-primary" />
                Enable automatic alerts
              </label>
            </div>
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-muted-foreground">{config.configured ? 'Replace webhook URL (optional)' : 'Webhook URL'}</span>
              <Input type="password" value={url} disabled={remove || Boolean(busy)} autoComplete="off" onChange={(e) => setUrl(e.target.value)} placeholder="https://hooks.slack.com/services/…" className="font-mono" />
            </label>
            {!validUrl && <p className="text-xs text-status-danger">Enter a Slack Incoming Webhook URL from hooks.slack.com/services/.</p>}
            {config.configured && <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
              <input type="checkbox" checked={remove} disabled={Boolean(busy)} onChange={(e) => { setRemove(e.target.checked); if (e.target.checked) { setUrl(''); setEnabledDraft(false) } }} />
              Remove saved webhook and disable alerts
            </label>}
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex-1 min-w-[180px] space-y-1.5">
                <span className="block text-xs font-medium text-muted-foreground">Administrator password</span>
                <Input type="password" value={password} disabled={Boolean(busy)} autoComplete="current-password" onChange={(e) => setPassword(e.target.value)} placeholder="Required to save changes" />
              </label>
              <Button type="submit" disabled={!canSave}>
                {busy === 'save' && <Loader2 className="h-4 w-4 animate-spin" />} Save Slack Settings
              </Button>
              <Button type="button" variant="outline" disabled={!config.configured || changed || Boolean(busy)} onClick={() => void test()}>
                {busy === 'test' ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-3.5 w-3.5" />} Send Test Alert
              </Button>
            </div>
            <div className="space-y-1 text-xs text-muted-foreground">
              <p>Webhook secrets are encrypted on the server. Automatic alerts run once per minute and notify when incidents change or recover.</p>
              <p>Last successful delivery {config.lastSentAt ? formatTimestamp(config.lastSentAt) : 'Never'}</p>
              {config.lastError && <p role="alert" className="text-status-danger">{config.lastError}</p>}
              <a href="https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/" target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">Create a Slack Incoming Webhook</a>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  )
}
