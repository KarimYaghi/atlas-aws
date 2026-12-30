const OK = new Set([
  'running',
  'available',
  'active',
  'in-use',
  'attached',
  'associated',
  'healthy',
  'enabled',
])
const DANGER = new Set([
  'stopped',
  'terminated',
  'failed',
  'error',
  'deleted',
  'detached',
  'blackhole',
  'invalid',
])

/** Brief 1.1: dots use ok/danger; everything else stays in the ink ramp. */
function dotColor(state: string | null): string {
  if (!state) return 'bg-line'
  const s = state.toLowerCase()
  if (OK.has(s)) return 'bg-ok'
  if (DANGER.has(s)) return 'bg-danger'
  return 'bg-lo'
}

export function StatusDot({
  state,
  showLabel = true,
}: {
  state: string | null
  showLabel?: boolean
}) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotColor(state)}`} />
      {showLabel && <span className="text-sm text-lo">{state ?? '—'}</span>}
    </span>
  )
}
