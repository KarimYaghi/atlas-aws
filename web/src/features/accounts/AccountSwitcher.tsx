import { Check, ChevronsUpDown, Plus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'

import { useAccounts } from '../../api/queries'
import { RegisterAccountDialog } from './RegisterAccountDialog'

export function AccountSwitcher({ activeAlias }: { activeAlias?: string }) {
  const { data: accounts } = useAccounts()
  const [open, setOpen] = useState(false)
  const [registerOpen, setRegisterOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [highlight, setHighlight] = useState(0)
  const rootRef = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()

  const active = accounts?.find((a) => a.account.alias === activeAlias)

  const filtered = useMemo(() => {
    const needle = filter.trim().toLowerCase()
    const all = accounts ?? []
    if (!needle) return all
    return all.filter(
      ({ account }) =>
        account.alias.toLowerCase().includes(needle) ||
        account.account_id.includes(needle) ||
        (account.client_name ?? '').toLowerCase().includes(needle),
    )
  }, [accounts, filter])

  useEffect(() => {
    if (!open) return
    function onPointerDown(e: PointerEvent) {
      if (!rootRef.current?.contains(e.target as globalThis.Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  useEffect(() => setHighlight(0), [filter, open])

  function select(alias: string) {
    setOpen(false)
    setFilter('')
    navigate(`/a/${encodeURIComponent(alias)}/inventory`)
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Escape') {
      setOpen(false)
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      setHighlight((h) => Math.min(h + 1, filtered.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setHighlight((h) => Math.max(h - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const item = filtered[highlight]
      if (item) select(item.account.alias)
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="flex h-8 items-center gap-2 rounded-md border border-line px-2.5 transition-colors duration-150 hover:bg-ink-2"
      >
        {active ? (
          <>
            <span className="text-sm font-medium text-hi">{active.account.alias}</span>
            <span className="font-mono text-xs text-lo">{active.account.account_id}</span>
          </>
        ) : (
          <span className="text-sm text-lo">Select account</span>
        )}
        <ChevronsUpDown size={14} className="text-lo" />
      </button>

      {open && (
        <div
          onKeyDown={onKeyDown}
          className="drawer-in absolute top-9 left-0 z-30 w-80 overflow-hidden rounded-md border border-line bg-ink-1 shadow-xl"
        >
          <input
            autoFocus
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter accounts…"
            aria-label="Filter accounts"
            className="h-9 w-full border-b border-line bg-ink-1 px-3 text-sm text-hi outline-none placeholder:text-lo"
          />
          <ul role="listbox" aria-label="Accounts" className="max-h-72 overflow-y-auto py-1">
            {filtered.length === 0 && (
              <li className="px-3 py-2 text-sm text-lo">No matching accounts</li>
            )}
            {filtered.map(({ account }, i) => (
              <li key={account.alias} role="option" aria-selected={account.alias === activeAlias}>
                <button
                  onClick={() => select(account.alias)}
                  onMouseEnter={() => setHighlight(i)}
                  className={`flex w-full items-center gap-2 px-3 py-2 text-left transition-colors duration-150 ${
                    i === highlight ? 'bg-ink-2' : ''
                  }`}
                >
                  <span className="w-4 shrink-0">
                    {account.alias === activeAlias && <Check size={14} className="text-accent" />}
                  </span>
                  <span className="flex-1 truncate">
                    <span className="block text-sm text-hi">{account.alias}</span>
                    {account.client_name && (
                      <span className="block text-xs text-lo">{account.client_name}</span>
                    )}
                  </span>
                  <span className="font-mono text-xs text-lo">{account.account_id}</span>
                </button>
              </li>
            ))}
          </ul>
          <button
            onClick={() => {
              setOpen(false)
              setRegisterOpen(true)
            }}
            className="flex h-9 w-full items-center gap-2 border-t border-line px-3 text-sm text-lo transition-colors duration-150 hover:bg-ink-2 hover:text-hi"
          >
            <Plus size={14} />
            Register account…
          </button>
        </div>
      )}

      <RegisterAccountDialog open={registerOpen} onClose={() => setRegisterOpen(false)} />
    </div>
  )
}
