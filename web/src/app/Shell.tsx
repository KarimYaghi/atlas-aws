import {
  Boxes,
  CircleDollarSign,
  Compass,
  History,
  LayoutGrid,
  MessageSquareText,
  Waypoints,
  type LucideIcon,
} from 'lucide-react'
import { NavLink, Outlet, useParams } from 'react-router'

import { FreshnessWidget } from '../features/accounts/FreshnessWidget'
import { AccountSwitcher } from '../features/accounts/AccountSwitcher'
import { AskAtlasPanel } from '../features/ai/AskAtlasPanel'
import { useAskAtlasController } from '../features/ai/askAtlas'
import { GlobalSearch } from '../features/inventory/GlobalSearch'

const REAL_NAV: { label: string; to: string; icon: LucideIcon }[] = [
  { label: 'Inventory', to: 'inventory', icon: Boxes },
  { label: 'Topology', to: 'topology', icon: Waypoints },
  { label: 'Timeline', to: 'timeline', icon: History },
  { label: 'Advisor', to: 'advisor', icon: Compass },
  { label: 'Pricing', to: 'pricing', icon: CircleDollarSign },
  { label: 'Services', to: 'services', icon: LayoutGrid },
]

export function Shell() {
  const { alias } = useParams()
  const ask = useAskAtlasController()

  return (
    <div className="flex h-screen">
      <aside className="flex w-[200px] shrink-0 flex-col border-r border-line max-[1100px]:w-14">
        <div className="flex h-12 items-center border-b border-line px-4 max-[1100px]:justify-center max-[1100px]:px-0">
          <span className="font-display text-lg font-medium tracking-[0.22em] text-hi select-none">
            A<span className="max-[1100px]:hidden">TLAS</span>
          </span>
        </div>

        <nav className="flex flex-1 flex-col gap-0.5 overflow-y-auto p-2" aria-label="Primary">
          {REAL_NAV.map(({ label, to, icon: Icon }) => (
            <NavLink
              key={label}
              to={alias ? `/a/${alias}/${to}` : '/'}
              end={alias === undefined}
              className={({ isActive }) =>
                `relative flex h-8 items-center gap-2.5 rounded px-2.5 text-sm transition-colors duration-150 ease-out max-[1100px]:justify-center max-[1100px]:px-0 ${
                  isActive
                    ? 'bg-ink-2 text-hi before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-accent'
                    : 'text-lo hover:bg-ink-2 hover:text-hi'
                }`
              }
            >
              <Icon size={16} className="shrink-0" />
              <span className="max-[1100px]:hidden">{label}</span>
            </NavLink>
          ))}

          <button
            onClick={() => ask.open()}
            className="relative flex h-8 items-center gap-2.5 rounded px-2.5 text-sm text-lo transition-colors duration-150 ease-out hover:bg-ink-2 hover:text-hi max-[1100px]:justify-center max-[1100px]:px-0"
          >
            <MessageSquareText size={16} className="shrink-0" />
            <span className="max-[1100px]:hidden">Ask ATLAS</span>
          </button>
        </nav>

        <div className="border-t border-line p-2">
          <FreshnessWidget alias={alias} />
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-3">
          <AccountSwitcher activeAlias={alias} />
          <GlobalSearch />
        </header>
        <div className="flex min-h-0 flex-1">
          <main className="graticule min-h-0 min-w-0 flex-1">
            <Outlet />
          </main>
          <AskAtlasPanel />
        </div>
      </div>
    </div>
  )
}
