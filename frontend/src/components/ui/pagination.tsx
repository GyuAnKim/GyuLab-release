import { ChevronLeft, ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/utils'

export function usePagination<T>(items: readonly T[], defaultPageSize = 6) {
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(defaultPageSize)

  const totalItems = items.length
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize))
  const safePage = Math.min(Math.max(1, page), totalPages)
  const startIndex = totalItems === 0 ? 0 : (safePage - 1) * pageSize
  const endIndex = Math.min(startIndex + pageSize, totalItems)
  const pageItems = items.slice(startIndex, endIndex)

  return {
    page: safePage,
    setPage,
    pageSize,
    setPageSize: (next: number) => {
      setPageSize(next)
      setPage(1)
    },
    totalItems,
    totalPages,
    startIndex,
    endIndex,
    pageItems,
  }
}

export function PaginationBar({
  page,
  totalPages,
  totalItems,
  startIndex,
  endIndex,
  pageSize,
  pageSizeOptions = [5, 10, 20],
  onPageChange,
  onPageSizeChange,
  className,
}: {
  page: number
  totalPages: number
  totalItems: number
  startIndex: number
  endIndex: number
  pageSize?: number
  pageSizeOptions?: number[]
  onPageChange: (page: number) => void
  onPageSizeChange?: (size: number) => void
  className?: string
}) {
  if (totalItems === 0) return null

  return (
    <div
      className={cn(
        'flex flex-wrap items-center justify-between gap-3 pt-1 text-xs text-muted-foreground',
        className,
      )}
    >
      <div className="flex items-center gap-3">
        <span className="tabular-nums">
          Showing <span className="font-medium text-foreground">{startIndex + 1}</span>–
          <span className="font-medium text-foreground">{endIndex}</span> of{' '}
          <span className="font-medium text-foreground">{totalItems}</span>
        </span>

        {onPageSizeChange && pageSize && (
          <div className="hidden sm:flex items-center gap-1.5">
            <span>Rows</span>
            <Select
              aria-label="Rows per page"
              value={String(pageSize)}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
              className="h-8 text-xs pl-2.5 pr-7"
            >
              {pageSizeOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </Select>
          </div>
        )}
      </div>

      {totalPages > 1 && (
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
            aria-label="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Prev
          </Button>

          <div className="flex items-center gap-1 px-1">
            {Array.from({ length: totalPages }, (_, idx) => idx + 1)
              .filter((p) => p === 1 || p === totalPages || Math.abs(p - page) <= 1)
              .map((p, idx, arr) => {
                const prev = arr[idx - 1]
                return (
                  <span key={p} className="inline-flex items-center gap-1">
                    {prev && p - prev > 1 && <span className="px-1 text-muted-foreground">…</span>}
                    <button
                      type="button"
                      onClick={() => onPageChange(p)}
                      className={cn(
                        'h-8 min-w-8 rounded-lg px-2.5 font-mono text-xs font-medium transition-colors cursor-pointer tabular-nums',
                        p === page
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:bg-accent hover:text-foreground',
                      )}
                    >
                      {p}
                    </button>
                  </span>
                )
              })}
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page >= totalPages}
            onClick={() => onPageChange(page + 1)}
            aria-label="Next page"
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}
    </div>
  )
}
