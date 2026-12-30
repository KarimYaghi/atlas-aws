/** Fetch wrapper: same-origin /api/v1 base, error-envelope handling.
 *
 * No token and no Authorization header here (PHASE7_SPEC Section 4) — it is
 * injected server-side by nginx in prod and by the Vite dev proxy in dev.
 * The browser never holds the secret.
 */

const BASE = '/api/v1'

/** Exposed for the SSE chat stream, which reads the body manually. */
export const API_BASE = BASE

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public detail: unknown = null,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string; detail?: unknown }
  detail?: unknown
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...init.headers,
      },
    })
  } catch {
    throw new ApiError(0, 'network_error', 'API unreachable — is the stack running?')
  }

  if (res.status === 204) return undefined as T
  const body: unknown = await res.json().catch(() => null)

  if (!res.ok) {
    const envelope = (body ?? {}) as ErrorEnvelope
    // app errors use {"error": {code, message, detail}}; FastAPI validation
    // errors fall back to {"detail": ...}
    const message =
      envelope.error?.message ??
      (typeof envelope.detail === 'string' ? envelope.detail : `HTTP ${res.status}`)
    throw new ApiError(
      res.status,
      envelope.error?.code ?? 'http_error',
      message,
      envelope.error?.detail ?? envelope.detail ?? null,
    )
  }
  return body as T
}

export function toQuery(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const qs = search.toString()
  return qs ? `?${qs}` : ''
}
