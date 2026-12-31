import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ask,
  errorText,
  getConversation,
  type AskEvent,
  type ConversationDetail,
  type Message,
  type RetrievalMode,
  type Source,
  type Timings,
} from '../api'

/** One question and its answer, the unit the thread view renders. */
export type Answer = {
  key: string
  question: string
  condensedQuery: string | null // what was searched, when a rewrite ran
  mode: RetrievalMode | null // how the sources were found; unknown for turns loaded from history
  text: string
  sources: Source[]
  status: 'streaming' | 'done' | 'error'
  cited: number[] // pages
  invalid: number[]
  citedTimes: number[] // seconds
  invalidTimes: number[]
  timings?: Timings
  error?: string
}

function apply(a: Answer, ev: AskEvent): Answer {
  switch (ev.type) {
    case 'sources':
      return { ...a, sources: ev.sources }
    case 'token':
      return { ...a, text: a.text + ev.text }
    case 'done':
      return {
        ...a,
        status: 'done',
        cited: ev.cited_pages,
        invalid: ev.invalid_citations,
        citedTimes: ev.cited_times,
        invalidTimes: ev.invalid_times,
        timings: ev.timings_ms,
        condensedQuery: ev.condensed_query,
      }
    case 'error':
      return { ...a, status: 'error', error: ev.message }
  }
}

const UNFINISHED: Partial<Record<Message['status'], string>> = {
  pending: 'This answer is still being written. Reload in a moment.',
  partial: 'The answer was cut off before it finished.',
  failed: 'No answer was saved for this question.',
}

/**
 * Stored messages -> question/answer pairs. An answer that failed or was cut off (the LLM
 * call failed, or the tab closed mid-stream) shows as an error turn, with any text it got.
 * Citation warnings are not stored, so restored turns show none.
 */
export function toAnswers(messages: Message[]): Answer[] {
  const out: Answer[] = []
  for (const m of messages) {
    if (m.role === 'user') {
      out.push({
        key: `m${m.id}`,
        question: m.content,
        condensedQuery: m.condensed_query,
        mode: null,
        text: '',
        sources: [],
        status: 'error',
        error: 'No answer was saved for this question.',
        cited: [],
        invalid: [],
        citedTimes: [],
        invalidTimes: [],
      })
    } else {
      const last = out[out.length - 1]
      if (last && last.text === '' && last.status === 'error') {
        out[out.length - 1] = {
          ...last,
          text: m.content,
          sources: m.sources ?? [],
          status: m.status === 'complete' ? 'done' : 'error',
          error: UNFINISHED[m.status],
        }
      }
    }
  }
  return out
}

/**
 * The open chat's turns: loaded from the API when the chat id changes, extended as new
 * answers stream in (SSE, ADR 0017). One stream at a time.
 */
export function useThread(conversationId: number | null) {
  const [chat, setChat] = useState<ConversationDetail | null>(null)
  const [answers, setAnswers] = useState<Answer[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  // A chat this tab just created and is streaming into: skip loading it from the API, which
  // would replace the live turn with whatever had been saved a moment earlier.
  const freshRef = useRef<number | null>(null)

  useEffect(() => () => abortRef.current?.abort(), [])

  // Closing the chat clears the thread. Done while rendering (React's "reset state when a
  // prop changes" pattern) instead of in an effect, so there is no extra render showing the
  // old chat's turns for a frame.
  const [shownId, setShownId] = useState(conversationId)
  if (shownId !== conversationId) {
    setShownId(conversationId)
    if (conversationId === null) {
      setChat(null)
      setAnswers([])
      setLoadError(null)
    }
  }

  const load = useCallback(async (id: number, signal?: AbortSignal) => {
    setLoading(true)
    try {
      const detail = await getConversation(id, signal)
      setChat(detail)
      setAnswers(toAnswers(detail.messages))
      setLoadError(null)
    } catch (err) {
      if (signal?.aborted) return
      setChat(null)
      setAnswers([])
      setLoadError(errorText(err))
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (conversationId === null) {
      abortRef.current?.abort() // leaving a chat stops its stream
      return
    }
    if (freshRef.current === conversationId) {
      freshRef.current = null
      return
    }
    abortRef.current?.abort()
    const controller = new AbortController()
    void load(conversationId, controller.signal)
    return () => controller.abort()
  }, [conversationId, load])

  /** Stream an answer into chat `id`. `fresh` = the chat was just created by this tab. */
  const submit = useCallback(
    async (id: number, question: string, mode: RetrievalMode, fresh = false) => {
      if (fresh) freshRef.current = id
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      const key = `live${Date.now()}`
      const update = (fn: (a: Answer) => Answer) =>
        setAnswers((all) => all.map((a) => (a.key === key ? fn(a) : a)))
      setAnswers((all) => [
        ...(fresh ? [] : all),
        {
          key,
          question,
          condensedQuery: null,
          mode,
          text: '',
          sources: [],
          status: 'streaming',
          cited: [],
          invalid: [],
          citedTimes: [],
          invalidTimes: [],
        },
      ])
      try {
        for await (const ev of ask(question, id, mode, controller.signal)) {
          update((a) => apply(a, ev))
        }
        // The stream can end without done/error if the connection drops.
        update((a) =>
          a.status === 'streaming'
            ? { ...a, status: 'error', error: 'The connection closed before the answer finished.' }
            : a,
        )
      } catch (err) {
        if (controller.signal.aborted) return
        update((a) => ({ ...a, status: 'error', error: errorText(err) }))
      }
    },
    [],
  )

  /** Re-read the chat's details (title, documents) without touching the turns on screen. */
  const refreshChat = useCallback(async (id: number) => {
    try {
      const detail = await getConversation(id)
      setChat((c) => (c && c.id === id ? { ...c, ...detail, messages: c.messages } : c))
    } catch {
      // Not worth an error banner: the next load shows the truth.
    }
  }, [])

  const streaming = answers.some((a) => a.status === 'streaming')
  return { chat, setChat, answers, loading, loadError, submit, streaming, reload: load, refreshChat }
}
