/** Minimal recursive JSON renderer — mono, tinted keys, no external dep (brief 3.3). */

function isEmptyContainer(value: unknown): boolean {
  return (
    value !== null && typeof value === 'object' && Object.keys(value as object).length === 0
  )
}

function Primitive({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="text-lo italic">null</span>
  if (typeof value === 'boolean') return <span className="text-lo italic">{String(value)}</span>
  if (typeof value === 'number') return <span className="text-hi">{String(value)}</span>
  return <span className="text-hi">&quot;{String(value)}&quot;</span>
}

export function JsonView({ value }: { value: unknown }) {
  if (isEmptyContainer(value)) {
    return <span className="text-lo">{Array.isArray(value) ? '[]' : '{}'}</span>
  }

  if (Array.isArray(value)) {
    return (
      <div className="flex flex-col gap-0.5 border-l border-line pl-3">
        {value.map((item, i) => (
          <Entry key={i} name={String(i)} value={item} />
        ))}
      </div>
    )
  }

  if (value !== null && typeof value === 'object') {
    return (
      <div className="flex flex-col gap-0.5">
        {Object.entries(value as Record<string, unknown>).map(([key, child]) => (
          <Entry key={key} name={key} value={child} />
        ))}
      </div>
    )
  }

  return <Primitive value={value} />
}

function Entry({ name, value }: { name: string; value: unknown }) {
  const nested = value !== null && typeof value === 'object' && !isEmptyContainer(value)
  if (!nested) {
    return (
      <div className="flex gap-1.5">
        <span className="shrink-0 text-lo">{name}:</span>
        {isEmptyContainer(value) ? (
          <span className="text-lo">{Array.isArray(value) ? '[]' : '{}'}</span>
        ) : (
          <Primitive value={value} />
        )}
      </div>
    )
  }
  return (
    <div>
      <span className="text-lo">{name}:</span>
      <div className="pl-3">
        <JsonView value={value} />
      </div>
    </div>
  )
}
