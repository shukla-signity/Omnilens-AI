// Typed client for the OmniLens API. All calls go to the same origin under /api (ADR 0009).

import { UNAUTHORIZED } from './auth'

/** `fetch` for private routes: a 401 means the session ended, so tell the login gate. */
async function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  const resp = await fetch(input, init)
  if (resp.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED))
  return resp
}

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

// ---- Documents -------------------------------------------------------------

export type DocumentInfo = {
  id: number
  filename: string
  sha256: string
  status: 'queued' | 'processing' | 'ready' | 'failed'
  error: string | null
  media_type: 'pdf' | 'video' | 'audio' // audio and video share the transcript pipeline
  mime_type: string | null // what the upload check recognised; null for files from before P3.5
  page_count: number | null // PDFs only; unknown until the worker has read the file
  duration_s: number | null // videos only; known once transcribed
  chunk_count: number
  version: number // 1, 2, 3... (ADR 0035)
  version_of: number | null // the version this one replaces
  superseded: boolean // a newer version exists: hidden in the library, citations still open it
}

// Upload answers 202 at once: the worker does the slow part (ADR 0021).
export type UploadResult = DocumentInfo & { already_uploaded: boolean }

// FastAPI errors look like {"detail": "text"} (or a list for 422 validation errors).
async function errorMessage(resp: Response): Promise<string> {
  // nginx's rate limit answers with an HTML page, not our JSON.
  if (resp.status === 429) return 'Too many requests. Wait a moment and try again.'
  try {
    const body = (await resp.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
    if (body.detail !== undefined) return JSON.stringify(body.detail)
  } catch {
    // body was not JSON; fall through
  }
  return `${resp.status} ${resp.statusText}`
}

/** Text for any thrown value, for showing in the UI. */
export const errorText = (err: unknown) => (err instanceof Error ? err.message : String(err))

export async function listDocuments(signal?: AbortSignal): Promise<DocumentInfo[]> {
  const resp = await apiFetch('/api/documents', { signal })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as DocumentInfo[]
}

/** Run ingestion again on a stored file (e.g. a video processed before sentence times existed). */
export async function reprocessDocument(id: number): Promise<DocumentInfo> {
  const resp = await apiFetch(`/api/documents/${id}/reprocess`, { method: 'POST' })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as DocumentInfo
}

/** Upload a new version of a document (ADR 0035). For a PDF only changed pages are parsed. */
export async function uploadVersion(id: number, file: File): Promise<DocumentInfo> {
  const form = new FormData()
  form.append('file', file)
  const resp = await apiFetch(`/api/documents/${id}/versions`, { method: 'POST', body: form })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as DocumentInfo
}

/** Delete a document everywhere (chunks, chat links, file). 409 while it is being processed. */
export async function deleteDocument(id: number): Promise<void> {
  const resp = await apiFetch(`/api/documents/${id}`, { method: 'DELETE' })
  if (!resp.ok) throw new Error(await errorMessage(resp))
}

export type TranscriptLine = { start_s: number; end_s: number; text: string }

/** Every sentence of a video, each with its own time, for the player's side panel. */
export async function fetchTranscript(id: number, signal?: AbortSignal): Promise<TranscriptLine[]> {
  const resp = await apiFetch(`/api/documents/${id}/transcript`, { signal })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as TranscriptLine[]
}

/** Upload a file; with `conversationId` it joins that chat at once (P3.5). */
export async function uploadDocument(file: File, conversationId?: number): Promise<UploadResult> {
  const form = new FormData()
  form.append('file', file) // the browser sets the multipart boundary header itself
  if (conversationId !== undefined) form.append('conversation_id', String(conversationId))
  const resp = await apiFetch('/api/documents', { method: 'POST', body: form })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as UploadResult
}

// ---- Asking (SSE over fetch, ADR 0017) -------------------------------------

// Region on the page as fractions (0..1) of its width/height, origin top-left.
export type BBox = { l: number; t: number; r: number; b: number }

/** One spoken sentence of a video with its own time (seconds). */
export type Segment = { s: number; e: number; t: string }

/** How /ask finds chunks (ADR 0027, 0028). `dense` is the default until retrieval is measured. */
export type RetrievalMode = 'dense' | 'keyword' | 'hybrid' | 'rerank'

export const RETRIEVAL_MODES: { id: RetrievalMode; label: string; hint: string }[] = [
  { id: 'dense', label: 'Dense', hint: 'Meaning: nearest embedding vectors' },
  { id: 'keyword', label: 'Keyword', hint: 'Words: Postgres full-text search' },
  { id: 'hybrid', label: 'Hybrid', hint: 'Dense + keyword, merged with Reciprocal Rank Fusion' },
  { id: 'rerank', label: 'Rerank', hint: 'Hybrid candidates re-scored by a cross-encoder' },
]

export type Source = {
  n: number
  chunk_id: number
  document_id: number
  filename: string
  page_number: number | null // null for video transcript chunks
  distance: number
  content: string
  kind: 'text' | 'table' | 'figure' | 'scan' | 'transcript'
  bbox: BBox | null // null when the parser could not tell where it was
  start_s: number | null // transcript chunks: seconds into the video
  end_s: number | null
  segments: Segment[] | null // transcript chunks: each sentence with its own time
  rerank_score: number | null // rerank mode only; higher = better answer
}

/** A source that sits on a PDF page (everything except a video transcript chunk). */
export type PdfSource = Source & { page_number: number }
export const isPdfSource = (s: Source): s is PdfSource => s.page_number !== null

/** 92.4 -> "01:32", 3725 -> "1:02:05": how a time is shown to a person. */
export function formatTime(seconds: number): string {
  const total = Math.floor(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

/** The first retrieved video chunk whose span contains this second (1 s slack, like the API). */
export function chunkAt(sources: Source[], seconds: number): Source | undefined {
  return sources.find(
    (s) => s.start_s !== null && s.end_s !== null && s.start_s - 1 <= seconds && seconds <= s.end_s,
  )
}

// `condense` is null when no rewrite ran (first turn, or outside a chat). All times are
// milliseconds from the start of the request, so they add up along the way.
export type Timings = {
  condense?: number | null
  retrieve: number
  ttft: number | null
  total: number
}

export type AskEvent =
  | { type: 'sources'; sources: Source[] }
  | { type: 'token'; text: string }
  | {
      type: 'done'
      cited_pages: number[]
      invalid_citations: number[]
      cited_times: number[] // seconds into a video
      invalid_times: number[]
      timings_ms: Timings
      message_id: number | null // the saved answer, when asked inside a chat
      condensed_query: string | null // what was actually searched (P3.5, ADR 0033)
    }
  | { type: 'error'; message: string }

/**
 * Incremental parser for a Server-Sent Events byte stream.
 * Network chunks can end anywhere (mid-line, mid-event, mid-UTF-8 character), so text is
 * buffered and an event is emitted only once its terminating blank line has arrived.
 */
export class SseParser {
  private buffer = ''

  push(text: string): { event: string; data: string }[] {
    this.buffer += text.replace(/\r\n/g, '\n')
    const out: { event: string; data: string }[] = []
    let end: number
    while ((end = this.buffer.indexOf('\n\n')) !== -1) {
      const block = this.buffer.slice(0, end)
      this.buffer = this.buffer.slice(end + 2)
      let event = 'message'
      const data: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith(':')) continue // comment / keep-alive
        const colon = line.indexOf(':')
        const field = colon === -1 ? line : line.slice(0, colon)
        const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '')
        if (field === 'event') event = value
        else if (field === 'data') data.push(value)
      }
      if (data.length > 0) out.push({ event, data: data.join('\n') })
    }
    return out
  }
}

/** POST /ask and yield events as they arrive. EventSource can't POST, so we use fetch. */
export async function* ask(
  question: string,
  conversationId: number,
  mode: RetrievalMode,
  signal?: AbortSignal,
): AsyncGenerator<AskEvent> {
  // Inside a chat, the API decides the scope (the chat's documents) and keeps the history.
  const resp = await apiFetch('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, conversation_id: conversationId, mode }),
    signal,
  })
  if (!resp.ok) throw new Error(await errorMessage(resp))
  if (!resp.body) throw new Error('This browser cannot stream responses')

  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader()
  const parser = new SseParser()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    for (const { event, data } of parser.push(value)) {
      yield { type: event, ...(JSON.parse(data) as object) } as AskEvent
    }
  }
}

// ---- Conversations (P3.5) --------------------------------------------------

export type Conversation = {
  id: number
  title: string
  created_at: string
  updated_at: string
  document_ids: number[] // the only documents this chat searches
  message_count: number
}

export type Message = {
  id: number
  role: 'user' | 'assistant'
  content: string
  status: 'pending' | 'complete' | 'partial' | 'failed' // how an assistant message ended
  condensed_query: string | null // user messages: the standalone query that was searched
  sources: Source[] | null // assistant messages: a snapshot of what was cited
  created_at: string
}

export type ConversationDetail = Conversation & { messages: Message[] }

async function json<T>(resp: Response): Promise<T> {
  if (!resp.ok) throw new Error(await errorMessage(resp))
  return (await resp.json()) as T
}

const JSON_HEADERS = { 'Content-Type': 'application/json' }

export const listConversations = (signal?: AbortSignal) =>
  apiFetch('/api/conversations', { signal }).then((r) => json<Conversation[]>(r))

export const getConversation = (id: number, signal?: AbortSignal) =>
  apiFetch(`/api/conversations/${id}`, { signal }).then((r) => json<ConversationDetail>(r))

export const createConversation = (documentIds: number[]) =>
  apiFetch('/api/conversations', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ document_ids: documentIds }),
  }).then((r) => json<Conversation>(r))

export const renameConversation = (id: number, title: string) =>
  apiFetch(`/api/conversations/${id}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify({ title }),
  }).then((r) => json<Conversation>(r))

export async function deleteConversation(id: number): Promise<void> {
  const resp = await apiFetch(`/api/conversations/${id}`, { method: 'DELETE' })
  if (!resp.ok && resp.status !== 404) throw new Error(await errorMessage(resp))
}

/** Give a chat more documents to search. */
export const attachDocuments = (conversationId: number, documentIds: number[]) =>
  apiFetch(`/api/conversations/${conversationId}/documents`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ document_ids: documentIds }),
  }).then((r) => json<Conversation>(r))

/** Stop a chat from searching a document. The document itself is kept. */
export const detachDocument = (conversationId: number, documentId: number) =>
  apiFetch(`/api/conversations/${conversationId}/documents/${documentId}`, {
    method: 'DELETE',
  }).then((r) => json<Conversation>(r))
