import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { PaginationBar, usePagination } from '@/components/ui/pagination'

function PaginationHarness() {
  const [count, setCount] = useState(12)
  const items = Array.from({ length: count }, (_, i) => `item-${i + 1}`)
  const p = usePagination(items, 5)

  return (
    <div>
      <button type="button" onClick={() => setCount(3)}>
        Shrink
      </button>
      <div data-testid="visible">{p.pageItems.join(',')}</div>
      <PaginationBar
        page={p.page}
        totalPages={p.totalPages}
        totalItems={p.totalItems}
        startIndex={p.startIndex}
        endIndex={p.endIndex}
        pageSize={p.pageSize}
        onPageChange={p.setPage}
        onPageSizeChange={p.setPageSize}
      />
    </div>
  )
}

describe('PaginationBar & usePagination', () => {
  it('navigates pages and safely clamps page index when filtered items shrink', () => {
    render(<PaginationHarness />)

    expect(screen.getByTestId('visible')).toHaveTextContent('item-1,item-2,item-3,item-4,item-5')

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    expect(screen.getByTestId('visible')).toHaveTextContent('item-6,item-7,item-8,item-9,item-10')

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    expect(screen.getByTestId('visible')).toHaveTextContent('item-11,item-12')

    // Shrinking total items to 3 automatically clamps back to page 1 without crashing
    fireEvent.click(screen.getByRole('button', { name: 'Shrink' }))
    expect(screen.getByTestId('visible')).toHaveTextContent('item-1,item-2,item-3')
  })
})
