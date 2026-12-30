import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

interface EmptyStateProps {
  icon?: LucideIcon
  title: string
  message?: string
  action?: ReactNode
}

export function EmptyState({ icon: Icon, title, message, action }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
      {Icon && <Icon size={28} strokeWidth={1.5} className="mb-2 text-lo" />}
      <h3 className="font-display text-lg font-medium text-hi">{title}</h3>
      {message && <p className="max-w-sm text-sm text-lo">{message}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  )
}
