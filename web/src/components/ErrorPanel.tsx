import { AlertTriangle } from 'lucide-react'

import { Button } from './Button'

interface ErrorPanelProps {
  message: string
  onRetry?: () => void
}

export function ErrorPanel({ message, onRetry }: ErrorPanelProps) {
  return (
    <div
      role="alert"
      className="flex items-center gap-3 rounded-md border border-danger/40 bg-ink-1 px-4 py-3"
    >
      <AlertTriangle size={16} className="shrink-0 text-danger" />
      <p className="flex-1 text-sm text-hi">{message}</p>
      {onRetry && (
        <Button size="sm" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  )
}
