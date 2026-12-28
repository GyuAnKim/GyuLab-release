import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { request } from '@/api/http'
import { ProjectStorageTab } from '@/features/projects/project-storage-tab'
import type { Project } from '@/types/domain'

vi.mock('@/api/http', () => ({ API_BASE: '/api/v1', request: vi.fn() }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
const project = { id: '7', name: 'me' } as Project
const state = { enabled: false, attached: false, mountPath: '/data', volume: null, message: 'Storage is not attached', backups: [] }
const clients: QueryClient[] = []
function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  clients.push(client)
  return render(<QueryClientProvider client={client}><ProjectStorageTab project={project} /></QueryClientProvider>)
}

describe('project storage', () => {
  afterEach(() => { cleanup(); clients.splice(0).forEach((client) => client.clear()) })
  beforeEach(() => { vi.mocked(request).mockReset() })
  it('requires the project name before activating /data', async () => {
    vi.mocked(request).mockResolvedValue(state)
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Enable /data storage' }))
    const submit = screen.getByRole('button', { name: 'Enable storage' })
    expect(submit).toBeDisabled()
    fireEvent.change(screen.getByPlaceholderText('me'), { target: { value: 'me' } })
    fireEvent.click(submit)
    await waitFor(() => expect(request).toHaveBeenCalledWith('/projects/7/storage/enable', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ confirmName: 'me' }),
    })))
  })
  it('disables backup and restore if the volume is detached', async () => {
    vi.mocked(request).mockResolvedValue({ ...state, enabled: true, backups: [
      { id: '1798331946-123456abcdef', bytes: 20, createdAt: new Date().toISOString(), reason: 'manual' },
    ] })
    show()
    expect(await screen.findByRole('button', { name: 'Create backup' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Restore' })).toBeDisabled()
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute('href', '/api/v1/projects/7/storage/backups/1798331946-123456abcdef/download')
  })
  it('renders an API error instead of showing storage as disabled', async () => {
    vi.mocked(request).mockRejectedValue(new Error('Administrator permission required'))
    show()
    expect(await screen.findByRole('alert')).toHaveTextContent('Administrator permission required')
    expect(screen.queryByRole('button', { name: 'Enable /data storage' })).not.toBeInTheDocument()
  })
  it('confirms deletion of a manual backup and preserves the activation backup', async () => {
    const id = '1798331946-123456abcdef'
    const list = { ...state, enabled: true, attached: true, backups: [
      { id, bytes: 20, createdAt: new Date().toISOString(), reason: 'manual' },
      { id: '1798331945-123456abcdef', bytes: 20, createdAt: new Date().toISOString(), reason: 'activation' },
    ] }
    vi.mocked(request).mockResolvedValue(list)
    show()
    const remove = await screen.findByRole('button', { name: 'Delete' })
    expect(screen.getAllByRole('button', { name: 'Delete' })).toHaveLength(1)
    fireEvent.click(remove)
    const submit = screen.getByRole('button', { name: 'Delete backup' })
    expect(submit).toBeDisabled()
    fireEvent.change(screen.getByPlaceholderText('me'), { target: { value: 'me' } })
    fireEvent.click(submit)
    await waitFor(() => expect(request).toHaveBeenCalledWith(`/projects/7/storage/backups/${id}`, expect.objectContaining({
      method: 'DELETE', body: JSON.stringify({ confirmName: 'me' }),
    })))
  })
})
