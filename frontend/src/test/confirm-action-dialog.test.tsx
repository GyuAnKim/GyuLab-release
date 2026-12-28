import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ConfirmActionDialog } from '@/components/ui/confirm-action-dialog'

describe('ConfirmActionDialog', () => {
  it('blocks confirmation when a safety precondition fails', () => {
    const onConfirm = vi.fn()
    render(
      <ConfirmActionDialog
        open
        onOpenChange={() => {}}
        title="Delete Project"
        targetResource="myproject"
        impactDescription="Simulated deletion"
        safetyChecks={[{ label: 'All databases detached', passed: false }]}
        confirmPhrase="myproject"
        confirmLabel="Delete"
        onConfirm={onConfirm}
      />,
    )

    fireEvent.change(screen.getByPlaceholderText('myproject'), { target: { value: 'myproject' } })
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('enables confirmation only when preconditions pass and phrase matches', async () => {
    const onConfirm = vi.fn()
    render(
      <ConfirmActionDialog
        open
        onOpenChange={() => {}}
        title="Delete Project"
        targetResource="delete-test"
        impactDescription="Simulated deletion"
        safetyChecks={[{ label: 'All databases detached', passed: true }]}
        confirmPhrase="delete-test"
        confirmLabel="Delete"
        onConfirm={onConfirm}
      />,
    )

    const btn = screen.getByRole('button', { name: 'Delete' })
    expect(btn).toBeDisabled()

    fireEvent.change(screen.getByPlaceholderText('delete-test'), { target: { value: 'wrong' } })
    expect(btn).toBeDisabled()

    fireEvent.change(screen.getByPlaceholderText('delete-test'), { target: { value: 'delete-test' } })
    expect(btn).toBeEnabled()

    fireEvent.click(btn)
    await waitFor(() => expect(onConfirm).toHaveBeenCalledTimes(1))
  })
})
