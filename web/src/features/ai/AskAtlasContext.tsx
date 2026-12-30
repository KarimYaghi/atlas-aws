/** App-level control for the Ask ATLAS slide-over so the sidebar and the
 *  resource drawer can both open it (spec 1). */

import { useMemo, useState, type ReactNode } from 'react'

import { AskAtlasCtx, type AskAtlasController } from './askAtlas'

export function AskAtlasProvider({ children }: { children: ReactNode }) {
  const [isOpen, setIsOpen] = useState(false)
  const [seed, setSeed] = useState<string | null>(null)
  const [seedNonce, setSeedNonce] = useState(0)

  const value = useMemo<AskAtlasController>(
    () => ({
      isOpen,
      seed,
      seedNonce,
      open: (s?: string) => {
        if (s) {
          setSeed(s)
          setSeedNonce((n) => n + 1)
        }
        setIsOpen(true)
      },
      close: () => setIsOpen(false),
    }),
    [isOpen, seed, seedNonce],
  )

  return <AskAtlasCtx.Provider value={value}>{children}</AskAtlasCtx.Provider>
}
