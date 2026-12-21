import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ask,
  errorText,
  type AskEvent,
  type RetrievalMode,
  type Source,
  type Timings,
} from '../api'

export type Answer = {
  question: string
  mode: RetrievalMode // how the sources were found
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
      }
    case 'error':
      return { ...a, status: 'error', error: ev.message }
  }
}

/** Ask a question and stream the answer in (SSE, ADR 0017). One answer at a time. */
export function useAsk() {
  const [answer, setAnswer] = useState<Answer | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Leaving the page must not leave a stream running.
  useEffect(() => () => abortRef.current?.abort(), [])

  const submit = useCallback(async (question: string, scope: number | null, mode: RetrievalMode) => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setAnswer({
      question,
      mode,
      text: '',
      sources: [],
      status: 'streaming',
      cited: [],
      invalid: [],
      citedTimes: [],
      invalidTimes: [],
    })
    try {
      for await (const ev of ask(question, scope, mode, controller.signal)) {
        setAnswer((a) => (a ? apply(a, ev) : a))
      }
      // The stream can end without done/error if the connection drops.
      setAnswer((a) =>
        a && a.status === 'streaming'
          ? { ...a, status: 'error', error: 'The connection closed before the answer finished.' }
          : a,
      )
    } catch (err) {
      if (controller.signal.aborted) return
      setAnswer((a) => (a ? { ...a, status: 'error', error: errorText(err) } : a))
    }
  }, [])

  return { answer, submit, streaming: answer?.status === 'streaming' }
}
