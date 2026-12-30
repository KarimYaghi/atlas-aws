import { X } from 'lucide-react'
import type { ReactNode } from 'react'

interface BadgeProps {
  children: ReactNode
  mono?: boolean
  onRemove?: () => void
  removeLabel?: string
  title?: string
  /** width/shrink overrides; replaces the default max-w-48 when set */
  className?: string
}

/** Small bordered chip — tags, filters, counts. */
export function Badge({ children, mono, onRemove, removeLabel, title, className }: BadgeProps) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 rounded border border-line bg-ink-2 px-1.5 py-0.5 text-2xs text-lo ${
        mono ? 'font-mono' : ''
      } ${className ?? 'max-w-48'}`}
    >
      <span className="truncate">{children}</span>
      {onRemove && (
        <button
          aria-label={removeLabel ?? 'Remove'}
          onClick={onRemove}
          className="-mr-0.5 rounded-sm p-0.5 transition-colors duration-150 hover:text-hi"
        >
          <X size={10} />
        </button>
      )}
    </span>
  )
}
