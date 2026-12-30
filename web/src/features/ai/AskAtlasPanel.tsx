/** Ask ATLAS — a right-side slide-over chat with streamed answers and inline
 *  tool chips (spec 1, 2.4). Opens from the sidebar and the resource drawer. */

import { Loader2, MessageSquareText, Send, Wrench, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router'

import { Button } from '../../components/Button'
import { useAskAtlasController } from './askAtlas'
import { type ToolChip, type Turn, useAskAtlas } from './useAskAtlas'

const TOOL_LABEL: Record<string, string> = {
  search_resources: 'searched resources',
  get_resource_detail: 'inspected resource',
  get_graph_summary: 'read inventory',
  check_reachability: 'checked reachability',
  get_exposure: 'checked exposure',
  find_pattern: 'swept all accounts',
  get_pricing: 'looked up pricing',
  diff_collections: 'diffed collections',
}

function Chip({ chip }: { chip: ToolChip }) {
  return (
    <span
      title={chip.inputSummary}
      className="inline-flex items-center gap-1 rounded border border-line bg-ink-2 px-1.5 py-0.5 text-2xs text-lo"
    >
      <Wrench size={10} className="text-accent" />
      {TOOL_LABEL[chip.tool] ?? chip.tool}
      {chip.resultSummary && <span className="text-hi">· {chip.resultSummary}</span>}
    </span>
  )
}

function TurnView({ turn }: { turn: Turn }) {
  if (turn.role === 'user') {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-lg rounded-br-sm bg-ink-2 px-3 py-2 text-sm text-hi">
          {turn.text}
        </div>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-1.5">
      {turn.tools.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {turn.tools.map((c, i) => (
            <Chip key={i} chip={c} />
          ))}
        </div>
      )}
      {turn.text ? (
        <div className="text-sm whitespace-pre-wrap text-hi">{turn.text}</div>
      ) : (
        !turn.done && <Loader2 size={14} className="animate-spin text-lo" />
      )}
    </div>
  )
}

export function AskAtlasPanel() {
  const { alias } = useParams()
  const controller = useAskAtlasController()
  const { turns, streaming, error, send, reset } = useAskAtlas(alias ?? null)
  const [input, setInput] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const lastSeed = useRef(0)

  // auto-send a seeded question (from the drawer's "Ask ATLAS about this")
  useEffect(() => {
    if (controller.isOpen && controller.seed && controller.seedNonce !== lastSeed.current) {
      lastSeed.current = controller.seedNonce
      void send(controller.seed)
    }
  }, [controller.isOpen, controller.seed, controller.seedNonce, send])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight })
  }, [turns])

  if (!controller.isOpen) return null

  function submit() {
    const text = input.trim()
    if (!text) return
    setInput('')
    void send(text)
  }

  return (
    <aside
      aria-label="Ask ATLAS"
      className="drawer-in flex w-[420px] shrink-0 flex-col border-l border-line bg-ink-1"
    >
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-4">
        <MessageSquareText size={16} className="text-accent" />
        <span className="font-display text-sm font-medium text-hi">Ask ATLAS</span>
        <span className="font-mono text-2xs text-lo">{alias ?? 'no account'}</span>
        <div className="ml-auto flex items-center gap-1">
          {turns.length > 0 && (
            <Button size="sm" variant="ghost" onClick={reset}>
              New
            </Button>
          )}
          <button
            aria-label="Close Ask ATLAS"
            onClick={controller.close}
            className="rounded p-1 text-lo transition-colors duration-150 hover:text-hi"
          >
            <X size={16} />
          </button>
        </div>
      </header>

      <div ref={scrollRef} className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
        {turns.length === 0 && (
          <div className="mt-6 text-center text-sm text-lo">
            Ask about your infrastructure — “which instances are stopped?”, “can web-1 reach the
            database on 5432?”, “what’s exposed to the internet?”
          </div>
        )}
        {turns.map((t, i) => (
          <TurnView key={i} turn={t} />
        ))}
        {error && <p className="text-xs text-danger">{error}</p>}
      </div>

      <form
        className="flex shrink-0 items-end gap-2 border-t border-line p-3"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              submit()
            }
          }}
          rows={1}
          placeholder="Ask about this account…"
          className="max-h-32 min-h-[38px] flex-1 resize-none rounded-md border border-line bg-ink-2 px-3 py-2 text-sm text-hi placeholder:text-lo focus:border-accent"
        />
        <Button type="submit" variant="primary" disabled={streaming || !input.trim()}>
          {streaming ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
        </Button>
      </form>
    </aside>
  )
}
