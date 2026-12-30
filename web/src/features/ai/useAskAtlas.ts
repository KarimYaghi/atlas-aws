/** Chat state for the Ask ATLAS panel: accumulates streamed text and tool
 *  chips per assistant turn, driven by the SSE client. */

import { useCallback, useRef, useState } from 'react'

import { streamChat } from '../../api/chat'
import type { ChatUsage } from '../../api/types'

export interface ToolChip {
  tool: string
  inputSummary: string
  resultSummary?: string
}

export type Turn =
  | { role: 'user'; text: string }
  | { role: 'assistant'; text: string; tools: ToolChip[]; done: boolean; usage?: ChatUsage | null }

export function useAskAtlas(scope: string | null) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [streaming, setStreaming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const sessionId = useRef<string | undefined>(undefined)
  const abort = useRef<AbortController | null>(null)

  const updateLast = useCallback((fn: (t: Extract<Turn, { role: 'assistant' }>) => void) => {
    setTurns((prev) => {
      const next = [...prev]
      const last = next[next.length - 1]
      if (last?.role === 'assistant') {
        const copy = { ...last, tools: [...last.tools] }
        fn(copy)
        next[next.length - 1] = copy
      }
      return next
    })
  }, [])

  const send = useCallback(
    async (message: string) => {
      if (!message.trim() || streaming) return
      setError(null)
      setStreaming(true)
      setTurns((prev) => [
        ...prev,
        { role: 'user', text: message },
        { role: 'assistant', text: '', tools: [], done: false },
      ])
      abort.current = new AbortController()
      try {
        await streamChat(
          { message, session_id: sessionId.current, account_scope: scope },
          (event) => {
            switch (event.event) {
              case 'session':
                sessionId.current = event.data.session_id
                break
              case 'text_delta':
                updateLast((t) => {
                  t.text += event.data.text
                })
                break
              case 'tool_started':
                updateLast((t) => {
                  t.tools.push({ tool: event.data.tool, inputSummary: event.data.input_summary })
                })
                break
              case 'tool_finished':
                updateLast((t) => {
                  for (let i = t.tools.length - 1; i >= 0; i--) {
                    const chip = t.tools[i]
                    if (chip && chip.tool === event.data.tool && !chip.resultSummary) {
                      t.tools[i] = { ...chip, resultSummary: event.data.result_summary }
                      break
                    }
                  }
                })
                break
              case 'done':
                updateLast((t) => {
                  t.done = true
                  t.usage = event.data.usage
                })
                break
            }
          },
          abort.current.signal,
        )
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Something went wrong.')
        updateLast((t) => {
          t.done = true
        })
      } finally {
        setStreaming(false)
      }
    },
    [scope, streaming, updateLast],
  )

  const reset = useCallback(() => {
    abort.current?.abort()
    sessionId.current = undefined
    setTurns([])
    setError(null)
    setStreaming(false)
  }, [])

  return { turns, streaming, error, send, reset }
}
