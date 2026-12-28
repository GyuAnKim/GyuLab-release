import { cva, type VariantProps } from 'class-variance-authority'
import type { HTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium leading-tight transition-colors whitespace-nowrap',
  {
    variants: {
      variant: {
        default: 'border-border bg-secondary text-secondary-foreground',
        outline: 'border-border bg-transparent text-muted-foreground',
        primary: 'border-primary/30 bg-primary/12 text-primary',
        healthy: 'border-status-healthy/30 bg-status-healthy/12 text-status-healthy',
        warning: 'border-status-warning/30 bg-status-warning/12 text-status-warning',
        danger: 'border-status-danger/30 bg-status-danger/12 text-status-danger',
        info: 'border-status-info/30 bg-status-info/12 text-status-info',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
)

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />
}
