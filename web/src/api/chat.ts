/** SSE client for POST /chat. Reads the streamed body manually and dispatches
 *  each `event:`/`data:` block to a handler. */

import { API_BASE } from './client'
import type { ChatEvent } from './types'

export interface ChatBody {
  session_id?: string
  message: string
  account_scope?: string | null
}

export async function streamChat(
  body: ChatBody,
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  // no Authorization header: the token is injected server-side (nginx / Vite proxy)
  const res = await fetch(`${API_BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })

  if (!res.ok) {
    if (res.status === 503) throw new Error('The AI layer is not configured (no API key).')
    if (res.status === 429) throw new Error("Today's AI token budget is used up. Try again tomorrow.")
    throw new Error(`Chat failed (HTTP ${res.status}).`)
  }
  if (!res.body) throw new Error('No response stream.')

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let sep: number
    while ((sep = buffer.indexOf('\n\n')) !== -1) {
      const block = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      const parsed = parseBlock(block)
      if (parsed) onEvent(parsed)
    }
  }
}

function parseBlock(block: string): ChatEvent | null {
  let event = ''
  let data = ''
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data += line.slice(5).trim()
  }
  if (!event || !data) return null
  try {
    return { event, data: JSON.parse(data) } as ChatEvent
  } catch {
    return null
  }
}
