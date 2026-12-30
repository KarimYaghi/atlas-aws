/** Static skeleton block — no shimmer (brief 1.4). */
export function Skeleton({ className = '' }: { className?: string }) {
  return <div aria-hidden="true" className={`rounded bg-ink-1 ${className}`} />
}
