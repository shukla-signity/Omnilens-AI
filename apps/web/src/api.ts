// Typed client for the OmniLens API. All calls go to the same origin under /api (ADR 0009).

export type Hello = {
  message: string
  postgres: string
  pgvector: string
}

export async function fetchHello(signal?: AbortSignal): Promise<Hello> {
  const resp = await fetch('/api/hello', { signal })
  if (!resp.ok) {
    throw new Error(`API returned ${resp.status} ${resp.statusText}`)
  }
  return (await resp.json()) as Hello
}
