import type { ButtonHTMLAttributes } from 'react'

type Variant = 'primary' | 'outline' | 'ghost'
type Size = 'sm' | 'md'

const VARIANT: Record<Variant, string> = {
  primary: 'bg-accent text-ink-0 font-medium hover:opacity-90 disabled:hover:opacity-100',
  outline: 'border border-line text-hi hover:bg-ink-2',
  ghost: 'text-lo hover:text-hi hover:bg-ink-2',
}

const SIZE: Record<Size, string> = {
  sm: 'h-7 px-2.5 text-xs rounded gap-1.5',
  md: 'h-9 px-3.5 text-sm rounded-md gap-2',
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  size?: Size
}

export function Button({
  variant = 'outline',
  size = 'md',
  className = '',
  type = 'button',
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center transition-colors duration-150 ease-out disabled:cursor-not-allowed disabled:opacity-50 ${VARIANT[variant]} ${SIZE[size]} ${className}`}
      {...rest}
    />
  )
}
