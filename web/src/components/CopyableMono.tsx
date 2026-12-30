import { Check, Copy } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

/** Mono string that copies itself on click and confirms for 1.2s (brief 3.3). */
export function CopyableMono({ value, className = '' }: { value: string; className?: string }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef<number>(undefined)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => setCopied(false), 1200)
    } catch {
      // clipboard unavailable (permissions/insecure context) — nothing to confirm
    }
  }

  return (
    <button
      onClick={() => void copy()}
      title="Click to copy"
      className={`group inline-flex max-w-full items-start gap-1.5 rounded text-left font-mono text-xs break-all text-lo transition-colors duration-150 hover:text-hi ${className}`}
    >
      <span className="min-w-0">{value}</span>
      <span className="mt-0.5 shrink-0">
        {copied ? (
          <span className="inline-flex items-center gap-1 text-ok">
            <Check size={12} />
            copied
          </span>
        ) : (
          <Copy size={12} className="opacity-0 transition-opacity duration-150 group-hover:opacity-100" />
        )}
      </span>
    </button>
  )
}
