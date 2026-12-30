/** Ask ATLAS controller context + hook (non-component module). */

import { createContext, useContext } from 'react'

export interface AskAtlasController {
  isOpen: boolean
  seed: string | null
  seedNonce: number
  open: (seed?: string) => void
  close: () => void
}

export const AskAtlasCtx = createContext<AskAtlasController | null>(null)

export function useAskAtlasController(): AskAtlasController {
  const ctx = useContext(AskAtlasCtx)
  if (!ctx) throw new Error('useAskAtlasController must be used within AskAtlasProvider')
  return ctx
}
