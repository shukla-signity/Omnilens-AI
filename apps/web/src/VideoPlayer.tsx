// Plays the video a source came from, starting at the cited moment (ADR 0024), with the whole
// transcript beside it.
//
// How "jump to second X" works: the <video> element streams the file from
// GET /documents/{id}/file. That endpoint answers HTTP Range requests (206 Partial Content),
// so the browser can ask for just the bytes around second X instead of downloading everything
// before it. Setting `video.currentTime = X` is all the seek needs.
//
// How the transcript follows the video: the element fires `timeupdate` about 4 times a second
// while playing. We keep that time in state; the active line is the last sentence whose start
// is at or before it.

import { useEffect, useRef, useState } from 'react'
import { errorText, fetchTranscript, formatTime, type Source, type TranscriptLine } from './api'
import { CloseIcon } from './components/Icons'

type Props = {
  source: Source // any chunk of the video: it only supplies the document and its name
  at: number // seconds to start from
  nonce: number // changes on every click, so clicking the SAME time again seeks again
  onClose: () => void
  audio?: boolean // an audio-only file: a slim player, no black video box
}

export function VideoPlayer({ source, at, nonce, onClose, audio = false }: Props) {
  // <audio> and <video> share HTMLMediaElement: currentTime, play() and timeupdate work the same.
  const video = useRef<HTMLMediaElement>(null)
  const lineRefs = useRef<(HTMLButtonElement | null)[]>([])
  const [lines, setLines] = useState<TranscriptLine[] | null>(null)
  const [lineError, setLineError] = useState<string | null>(null)
  const [now, setNow] = useState(at)

  useEffect(() => {
    const controller = new AbortController()
    fetchTranscript(source.document_id, controller.signal)
      .then(setLines)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setLineError(errorText(err))
      })
    return () => controller.abort()
  }, [source.document_id])

  // Seek whenever a citation is clicked (`at`/`nonce` change).
  useEffect(() => {
    const el = video.current
    if (!el) return
    const seek = () => {
      el.currentTime = at
      // The click that opened the player counts as the user gesture browsers require
      // before they allow playback with sound. If it still refuses, the controls remain.
      void el.play().catch(() => {})
    }
    // Before the file's header has loaded the browser doesn't know its length, and a seek
    // would be ignored: wait for `loadedmetadata`.
    if (el.readyState >= 1) seek()
    else el.addEventListener('loadedmetadata', seek, { once: true })
    return () => el.removeEventListener('loadedmetadata', seek)
  }, [at, nonce])

  // 0.25 s of slack so a line lights up just as its first word starts.
  const active = lines ? lines.findLastIndex((l) => l.start_s <= now + 0.25) : -1

  // Keep the active line visible inside the transcript list (and nowhere else on the page).
  useEffect(() => {
    lineRefs.current[active]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [active])

  function jump(seconds: number) {
    const el = video.current
    if (!el) return
    el.currentTime = seconds
    void el.play().catch(() => {})
  }

  return (
    <aside aria-label="Video player" className="flex h-full min-h-0 flex-col">
      <header className="flex items-center gap-2 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold" title={source.filename}>
            {source.filename}
          </p>
          <p className="text-xs text-zinc-500 tabular-nums dark:text-zinc-400">
            {formatTime(now)} · started from {formatTime(at)}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close player"
          className="flex size-8 cursor-pointer items-center justify-center rounded-lg text-zinc-500 transition-colors hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800"
        >
          <CloseIcon className="size-4" />
        </button>
      </header>

      {audio ? (
        <div className="border-b border-zinc-200 p-3 dark:border-zinc-800">
          <audio
            ref={(el) => {
              video.current = el
            }}
            className="w-full"
            controls
            preload="metadata"
            src={`/api/documents/${source.document_id}/file`}
            onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
          />
        </div>
      ) : (
        <div className="bg-black">
          <video
            ref={(el) => {
              video.current = el
            }}
            className="aspect-video max-h-[45vh] w-full"
            controls
            // `metadata`: fetch only the header up front; the rest streams as it plays.
            preload="metadata"
            src={`/api/documents/${source.document_id}/file`}
            onTimeUpdate={(e) => setNow(e.currentTarget.currentTime)}
          />
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto p-2" aria-label="Transcript">
        <h3 className="px-2 pt-1 pb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase dark:text-zinc-400">
          Transcript
        </h3>
        {lineError && (
          <p role="alert" className="px-2 text-sm text-red-600 dark:text-red-400">
            Could not load the transcript: {lineError}
          </p>
        )}
        {!lines && !lineError && <p className="px-2 text-sm text-zinc-500">Loading transcript…</p>}
        <ol>
          {lines?.map((line, i) => (
            <li key={`${line.start_s}-${i}`}>
              <button
                ref={(el) => {
                  lineRefs.current[i] = el
                }}
                type="button"
                aria-current={i === active ? 'true' : undefined}
                onClick={() => jump(line.start_s)}
                className={`flex w-full cursor-pointer items-baseline gap-3 rounded-lg px-2 py-1.5 text-left text-sm transition-colors ${
                  i === active
                    ? 'bg-emerald-50 text-emerald-900 dark:bg-emerald-500/15 dark:text-emerald-100'
                    : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900'
                }`}
              >
                <span
                  className={`shrink-0 text-xs font-semibold tabular-nums ${
                    i === active ? 'text-emerald-700 dark:text-emerald-300' : 'text-zinc-400'
                  }`}
                >
                  {formatTime(line.start_s)}
                </span>
                <span>{line.text}</span>
              </button>
            </li>
          ))}
        </ol>
      </div>
    </aside>
  )
}
