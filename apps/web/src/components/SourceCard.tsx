import { useState } from 'react'
import { formatTime, isPdfSource, type Source } from '../api'
import { FileIcon, PlayIcon, VideoIcon } from './Icons'

// Whole class names, not built from pieces: Tailwind finds classes by scanning for literals.
const KIND: Record<Source['kind'], { label: string; badge: string }> = {
  text: { label: 'text', badge: 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300' },
  table: { label: 'table', badge: 'bg-blue-100 text-blue-700 dark:bg-blue-500/20 dark:text-blue-300' },
  figure: {
    label: 'figure',
    badge: 'bg-violet-100 text-violet-700 dark:bg-violet-500/20 dark:text-violet-300',
  },
  scan: { label: 'scan', badge: 'bg-amber-100 text-amber-700 dark:bg-amber-500/20 dark:text-amber-300' },
  transcript: {
    label: 'transcript',
    badge: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300',
  },
}

const timeButton =
  'shrink-0 cursor-pointer rounded bg-emerald-50 px-1.5 py-0.5 text-xs font-semibold tabular-nums text-emerald-700 transition-colors hover:bg-emerald-600 hover:text-white dark:bg-emerald-500/15 dark:text-emerald-300 dark:hover:bg-emerald-500 dark:hover:text-white'

type Props = {
  source: Source
  active: boolean // this source is open in the side panel
  onOpen: () => void // PDF: show the page/region
  onSeek: (seconds: number) => void // video: play from this second
}

export function SourceCard({ source, active, onOpen, onSeek }: Props) {
  const [expanded, setExpanded] = useState(false)
  const kind = KIND[source.kind]
  const isPdf = isPdfSource(source)
  const long = source.content.length > 260

  return (
    <li
      className={`rounded-xl border bg-white p-3 shadow-sm transition-shadow dark:bg-zinc-900 ${
        active
          ? 'border-accent ring-2 ring-accent/20 dark:border-indigo-400'
          : 'border-zinc-200 dark:border-zinc-800'
      }`}
    >
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {isPdf ? (
          <FileIcon className="size-4 shrink-0 text-zinc-400" />
        ) : (
          <VideoIcon className="size-4 shrink-0 text-zinc-400" />
        )}
        <span className="font-medium">{source.filename}</span>
        <span className="text-zinc-500 dark:text-zinc-400">
          {isPdf ? `page ${source.page_number}` : `from ${formatTime(source.start_s ?? 0)}`}
        </span>
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${kind.badge}`}>
          {kind.label}
        </span>
        {source.rerank_score !== null ? (
          <span
            className="ml-auto text-xs font-medium text-accent dark:text-indigo-300"
            title="Cross-encoder score: higher means the chunk answers the question better. Only comparable within one answer."
          >
            rerank {source.rerank_score.toFixed(2)}
          </span>
        ) : (
          <span className="ml-auto text-xs text-zinc-400" title="Cosine distance: lower is closer">
            distance {source.distance}
          </span>
        )}
      </div>

      {source.segments && source.segments.length > 0 ? (
        // Every sentence with its own time. Clicking one plays the video from exactly there.
        <ul className="mt-2 space-y-1 text-sm">
          {source.segments.map((seg) => (
            <li key={seg.s} className="flex items-baseline gap-2">
              <button
                type="button"
                className={timeButton}
                title={`Play from ${formatTime(seg.s)}`}
                onClick={() => onSeek(seg.s)}
              >
                {formatTime(seg.s)}
              </button>
              <span className="text-zinc-700 dark:text-zinc-300">{seg.t}</span>
            </li>
          ))}
        </ul>
      ) : (
        <>
          <p
            className={`mt-2 whitespace-pre-wrap text-sm text-zinc-700 dark:text-zinc-300 ${
              expanded ? '' : 'line-clamp-4'
            }`}
          >
            {source.content}
          </p>
          {long && (
            <button
              type="button"
              className="mt-1 cursor-pointer text-xs font-medium text-accent hover:underline dark:text-indigo-300"
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? 'Show less' : 'Show more'}
            </button>
          )}
        </>
      )}

      <div className="mt-3 flex gap-2">
        {isPdf ? (
          <button
            type="button"
            onClick={onOpen}
            className="cursor-pointer rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-indigo-700 dark:bg-indigo-500 dark:hover:bg-indigo-400"
          >
            {source.bbox ? 'Show region' : 'Show page'}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => onSeek(source.start_s ?? 0)}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 dark:bg-emerald-500 dark:hover:bg-emerald-400"
          >
            <PlayIcon className="size-3" />
            Play from {formatTime(source.start_s ?? 0)}
          </button>
        )}
      </div>
    </li>
  )
}
