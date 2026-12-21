import { useEffect, useRef, useState } from 'react'
import {
  RETRIEVAL_MODES,
  formatTime,
  type DocumentInfo,
  type RetrievalMode,
  type Source,
} from '../api'
import type { Answer } from '../hooks/useAsk'
import { AnswerText } from './Citation'
import { CloseIcon, SendIcon, SparkIcon } from './Icons'
import { SourceCard } from './SourceCard'

const EXAMPLES = [
  'Summarize this document',
  'What does the table say about prices?',
  'Give me a summary of the meeting with timestamps',
]

type Props = {
  answer: Answer | null
  streaming: boolean
  scopeDoc: DocumentInfo | null // null = all documents
  hasReadyDocs: boolean
  activeChunkId: number | null // the source open in the side panel
  mode: RetrievalMode
  onModeChange: (mode: RetrievalMode) => void
  onAsk: (question: string) => void
  onClearScope: () => void
  onOpenPage: (s: Source) => void
  onSeek: (source: Source, seconds: number) => void
  onSeekTime: (seconds: number) => void // from a chip in the answer: the chunk is found by time
}

export function Chat({
  answer,
  streaming,
  scopeDoc,
  hasReadyDocs,
  activeChunkId,
  mode,
  onModeChange,
  onAsk,
  onClearScope,
  onOpenPage,
  onSeek,
  onSeekTime,
}: Props) {
  const [question, setQuestion] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)

  // Grow the textarea with its content (up to 8 rem), then scroll inside it.
  useEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`
  }, [question])

  function submit() {
    const q = question.trim()
    if (!q || streaming) return
    onAsk(q)
    setQuestion('')
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-4 py-6 sm:px-6">
          {!answer ? (
            <div className="flex flex-col items-center gap-4 pt-16 text-center">
              <div className="flex size-12 items-center justify-center rounded-2xl bg-accent-soft text-accent dark:bg-indigo-500/20 dark:text-indigo-300">
                <SparkIcon className="size-6" />
              </div>
              <h1 className="text-2xl font-semibold tracking-tight">Ask your documents and videos</h1>
              <p className="max-w-md text-sm text-zinc-500 dark:text-zinc-400">
                {hasReadyDocs
                  ? 'Answers cite the exact page, table region or video second they came from. Click a citation to see it.'
                  : 'Upload a PDF or an MP4 on the left to get started.'}
              </p>
              <div className="flex flex-wrap justify-center gap-2 pt-2">
                {EXAMPLES.map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    onClick={() => {
                      setQuestion(ex)
                      box.current?.focus()
                    }}
                    className="cursor-pointer rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-sm text-zinc-600 transition-colors hover:border-accent hover:text-accent dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:border-indigo-400 dark:hover:text-indigo-300"
                  >
                    {ex}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <article className="space-y-5">
              <h2 className="text-xl font-semibold tracking-tight">{answer.question}</h2>

              <div
                role="region"
                aria-label="Answer"
                aria-busy={answer.status === 'streaming'}
                className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900"
              >
                {answer.text === '' && answer.status === 'streaming' ? (
                  <p className="animate-pulse text-sm text-zinc-500">Searching and thinking…</p>
                ) : (
                  <AnswerText
                    text={answer.text}
                    sources={answer.sources}
                    onPage={onOpenPage}
                    onTime={onSeekTime}
                  />
                )}
                {answer.status === 'streaming' && answer.text !== '' && (
                  <span className="animate-pulse text-accent">▍</span>
                )}
                {answer.timings && (
                  <p className="mt-3 border-t border-zinc-100 pt-2 text-xs text-zinc-400 dark:border-zinc-800">
                    retrieval {answer.timings.retrieve} ms · first token {answer.timings.ttft ?? '–'}{' '}
                    ms · total {answer.timings.total} ms
                  </p>
                )}
              </div>

              {answer.status === 'error' && (
                <p
                  role="alert"
                  className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
                >
                  {answer.error}
                </p>
              )}
              {answer.invalid.length > 0 && (
                <Warning>
                  Cited page(s) {answer.invalid.join(', ')} were not among the retrieved sources;
                  treat with caution.
                </Warning>
              )}
              {answer.invalidTimes.length > 0 && (
                <Warning>
                  Cited time(s) {answer.invalidTimes.map(formatTime).join(', ')} were not within the
                  retrieved video sources; treat with caution.
                </Warning>
              )}

              {answer.sources.length > 0 && (
                <section aria-label="Sources">
                  <h3 className="mb-2 text-sm font-semibold text-zinc-500 dark:text-zinc-400">
                    Sources ({answer.sources.length})
                    <span
                      className="ml-2 rounded-full bg-zinc-100 px-2 py-0.5 text-xs font-medium text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"
                      title="How these sources were found"
                    >
                      {answer.mode}
                    </span>
                  </h3>
                  <ol className="space-y-3">
                    {answer.sources.map((s) => (
                      <SourceCard
                        key={s.chunk_id}
                        source={s}
                        active={activeChunkId === s.chunk_id}
                        onOpen={() => onOpenPage(s)}
                        onSeek={(seconds) => onSeek(s, seconds)}
                      />
                    ))}
                  </ol>
                </section>
              )}
            </article>
          )}
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
        className="border-t border-zinc-200 bg-white/80 px-4 py-3 backdrop-blur sm:px-6 dark:border-zinc-800 dark:bg-zinc-950/80"
      >
        <div className="mx-auto max-w-3xl">
          <div className="mb-2 flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
            <span>Searching in</span>
            {scopeDoc ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-accent-soft py-0.5 pr-1 pl-2.5 font-medium text-accent dark:bg-indigo-500/20 dark:text-indigo-300">
                {scopeDoc.filename}
                <button
                  type="button"
                  aria-label="Search all documents"
                  onClick={onClearScope}
                  className="cursor-pointer rounded-full p-0.5 hover:bg-accent/15"
                >
                  <CloseIcon className="size-3" />
                </button>
              </span>
            ) : (
              <span className="font-medium">all documents</span>
            )}
            <div
              role="radiogroup"
              aria-label="Retrieval mode"
              className="ml-auto inline-flex rounded-lg bg-zinc-100 p-0.5 dark:bg-zinc-800"
            >
              {RETRIEVAL_MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  role="radio"
                  aria-checked={mode === m.id}
                  title={m.hint}
                  disabled={streaming}
                  onClick={() => onModeChange(m.id)}
                  className={`cursor-pointer rounded-md px-2 py-1 font-medium transition-colors disabled:cursor-not-allowed ${
                    mode === m.id
                      ? 'bg-white text-accent shadow-sm dark:bg-zinc-700 dark:text-indigo-300'
                      : 'text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/20 dark:border-zinc-700 dark:bg-zinc-900 dark:focus-within:border-indigo-400">
            <textarea
              ref={box}
              aria-label="Question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  submit()
                }
              }}
              placeholder="Ask a question about your documents…"
              rows={1}
              maxLength={1000}
              className="max-h-32 min-h-10 flex-1 resize-none bg-transparent px-2 py-2 text-sm outline-none placeholder:text-zinc-400"
            />
            <button
              type="submit"
              disabled={!question.trim() || streaming}
              aria-label={streaming ? 'Answering' : 'Ask'}
              className="flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-xl bg-accent text-white transition-colors hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-zinc-200 disabled:text-zinc-400 dark:bg-indigo-500 dark:hover:bg-indigo-400 dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
            >
              <SendIcon className="size-5" />
            </button>
          </div>
          <p className="mt-1.5 text-center text-xs text-zinc-400">
            Enter to send · Shift+Enter for a new line
          </p>
        </div>
      </form>
    </div>
  )
}

function Warning({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
      {children}
    </p>
  )
}
