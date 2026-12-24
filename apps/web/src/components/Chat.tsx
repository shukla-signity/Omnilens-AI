import { useEffect, useRef, useState } from 'react'
import {
  RETRIEVAL_MODES,
  formatTime,
  type DocumentInfo,
  type RetrievalMode,
  type Source,
} from '../api'
import type { Answer } from '../hooks/useThread'
import { AnswerText } from './Citation'
import { CloseIcon, SendIcon, SparkIcon } from './Icons'
import { SourceCard } from './SourceCard'

const EXAMPLES = [
  'Summarize this document',
  'What does the table say about prices?',
  'Give me a summary of the meeting with timestamps',
]

type Props = {
  answers: Answer[] // the open chat's turns, oldest first; empty = nothing asked yet
  streaming: boolean
  loading: boolean // an old chat is being fetched
  loadError: string | null
  // What the next question searches: a chat's documents, or (no chat open) the documents the
  // new chat will get. null = every ready document.
  scopeDocs: DocumentInfo[] | null
  inChat: boolean
  hasReadyDocs: boolean
  activeChunkId: number | null // the source open in the side panel
  mode: RetrievalMode
  onModeChange: (mode: RetrievalMode) => void
  onAsk: (question: string) => void
  onClearScope: () => void // only offered before a chat exists
  onOpenPage: (s: Source) => void
  onSeek: (source: Source, seconds: number) => void
  // From a time chip in an answer: the chunk is found by time among THAT turn's sources.
  onSeekTime: (seconds: number, sources: Source[]) => void
}

export function Chat({
  answers,
  streaming,
  loading,
  loadError,
  scopeDocs,
  inChat,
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
  const bottom = useRef<HTMLDivElement>(null)
  const last = answers[answers.length - 1]

  // Keep the newest turn in view: when a chat opens, a turn is added, or tokens stream in.
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [answers.length, last?.text, loading])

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
          {loadError ? (
            <p
              role="alert"
              className="mt-16 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
            >
              Could not open this chat: {loadError}
            </p>
          ) : loading ? (
            <p className="animate-pulse pt-16 text-center text-sm text-zinc-500">Loading chat…</p>
          ) : answers.length === 0 ? (
            <div className="flex flex-col items-center gap-4 pt-16 text-center">
              <div className="flex size-12 items-center justify-center rounded-2xl bg-accent-soft text-accent dark:bg-indigo-500/20 dark:text-indigo-300">
                <SparkIcon className="size-6" />
              </div>
              <h1 className="text-2xl font-semibold tracking-tight">
                {inChat ? 'Ask a question in this chat' : 'Ask your documents and videos'}
              </h1>
              <p className="max-w-md text-sm text-zinc-500 dark:text-zinc-400">
                {hasReadyDocs
                  ? 'Each chat remembers its conversation and searches only its own documents. Answers cite the exact page, table region or video second.'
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
            <div className="space-y-10">
              {answers.map((a) => (
                <Turn
                  key={a.key}
                  answer={a}
                  activeChunkId={activeChunkId}
                  onOpenPage={onOpenPage}
                  onSeek={onSeek}
                  onSeekTime={(seconds) => onSeekTime(seconds, a.sources)}
                />
              ))}
              <div ref={bottom} />
            </div>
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
            {scopeDocs === null ? (
              <span className="font-medium">all documents</span>
            ) : scopeDocs.length === 0 ? (
              <span className="font-medium text-amber-600 dark:text-amber-400">no documents</span>
            ) : (
              <span className="flex min-w-0 flex-wrap gap-1">
                {scopeDocs.map((d) => (
                  <span
                    key={d.id}
                    className="inline-flex max-w-48 items-center gap-1 rounded-full bg-accent-soft py-0.5 pr-1 pl-2.5 font-medium text-accent dark:bg-indigo-500/20 dark:text-indigo-300"
                  >
                    <span className="truncate" title={d.filename}>
                      {d.filename}
                    </span>
                    {!inChat && (
                      <button
                        type="button"
                        aria-label="Search all documents"
                        onClick={onClearScope}
                        className="cursor-pointer rounded-full p-0.5 hover:bg-accent/15"
                      >
                        <CloseIcon className="size-3" />
                      </button>
                    )}
                  </span>
                ))}
              </span>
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
              placeholder={inChat ? 'Ask a follow-up…' : 'Ask a question to start a new chat…'}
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

/** One question and its answer, with sources and warnings. */
function Turn({
  answer,
  activeChunkId,
  onOpenPage,
  onSeek,
  onSeekTime,
}: {
  answer: Answer
  activeChunkId: number | null
  onOpenPage: (s: Source) => void
  onSeek: (source: Source, seconds: number) => void
  onSeekTime: (seconds: number) => void
}) {
  const rewritten =
    answer.condensedQuery !== null &&
    answer.condensedQuery.trim().toLowerCase() !== answer.question.trim().toLowerCase()
  return (
  <article className="space-y-5">
    <div>
      <h2 className="text-xl font-semibold tracking-tight">{answer.question}</h2>
      {rewritten && (
        <p
          className="mt-1 text-xs text-zinc-500 dark:text-zinc-400"
          title="Follow-ups are rewritten into a standalone question before searching (ADR 0033)"
        >
          Searched for: <span className="italic">{answer.condensedQuery}</span>
        </p>
      )}
    </div>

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
          {answer.timings.condense != null && <>rewrite {answer.timings.condense} ms · </>}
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
          {answer.mode && (
            <span
              className="ml-2 rounded-full bg-zinc-100 px-2 py-0.5 text-xs font-medium text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"
              title="How these sources were found"
            >
              {answer.mode}
            </span>
          )}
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
  )
}
