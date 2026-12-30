import type { Significance } from '../../api/types'

/** Fixed presentation order: security first, cosmetic last (spec 2.3). */
export const SIGNIFICANCE_ORDER: Significance[] = [
  'security',
  'structural',
  'state',
  'config',
  'cosmetic',
]

export const SIGNIFICANCE_LABEL: Record<Significance, string> = {
  security: 'Security',
  structural: 'Structural',
  state: 'State',
  config: 'Config',
  cosmetic: 'Cosmetic',
}

/** Dot colour per significance — token classes only. */
export const SIGNIFICANCE_DOT: Record<Significance, string> = {
  security: 'bg-danger',
  structural: 'bg-accent',
  state: 'bg-warn',
  config: 'bg-lo',
  cosmetic: 'bg-lo/50',
}
