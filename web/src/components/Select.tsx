import { ChevronDown } from 'lucide-react'

export interface SelectOption {
  value: string
  label: string
}

interface SelectProps {
  value: string
  onChange: (value: string) => void
  options: SelectOption[]
  /** label of the empty option, e.g. "Type" — empty string value clears */
  placeholder: string
  ariaLabel?: string
  mono?: boolean
}

export function Select({ value, onChange, options, placeholder, ariaLabel, mono }: SelectProps) {
  return (
    <span className="relative inline-block">
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label={ariaLabel ?? placeholder}
        className={`h-8 appearance-none rounded-md border border-line bg-ink-2 pr-7 pl-2.5 text-sm transition-colors duration-150 hover:border-lo ${
          value ? 'text-hi' : 'text-lo'
        } ${mono ? 'font-mono text-xs' : ''}`}
      >
        <option value="">{placeholder}</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <ChevronDown
        size={13}
        className="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 text-lo"
      />
    </span>
  )
}
