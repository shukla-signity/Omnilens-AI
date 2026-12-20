import type { ReactNode } from 'react'
import { chunkAt, type Source } from '../api'

// One time is mm:ss or h:mm:ss. A bracket holds one or several ("[00:25, 00:45]"), like pages.
// Models write the list form even when asked for one time per bracket, so both are accepted.
const TIME = String.raw`(?:\d+:)?\d{1,2}:\d{2}`
const CITATION = new RegExp(
  String.raw`(\[pages?\s+\d+(?:\s*(?:[,\-–&]|and)\s*\d+)*\]|\[\s*${TIME}(?:\s*(?:[,;&\-–]|and)\s*${TIME})*\s*\])`,
  'i',
)
const ONE_TIME = new RegExp(`(${TIME})`)

/** "1:02:05" -> 3725. */
function toSeconds(time: string): number {
  const [s, m, h] = time.split(':').reverse().map(Number)
  return (h ?? 0) * 3600 + m * 60 + s
}

const chip =
  'mx-0.5 inline-flex items-center rounded-md px-1.5 py-0.5 align-baseline text-xs font-semibold tabular-nums'
// A playable/openable citation: a button. One the model invented (not in the sources): plain.
const chipLive = `${chip} cursor-pointer bg-accent-soft text-accent transition-colors hover:bg-accent hover:text-white dark:bg-indigo-500/20 dark:text-indigo-300 dark:hover:bg-indigo-500 dark:hover:text-white`
const chipDead = `${chip} bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400`

type Handlers = {
  sources: Source[]
  onPage: (s: Source) => void
  onTime: (seconds: number) => void
}

/** Turn "[page 3]" and "[01:30]" inside one line of text into chips; the rest stays text. */
function withCitations(text: string, { sources, onPage, onTime }: Handlers, keyBase: string) {
  return text.split(CITATION).map((part, i) => {
    const key = `${keyBase}-${i}`
    if (!CITATION.test(part)) return part
    if (!/^\[pages?\s/i.test(part)) {
      // "[00:25, 00:45]" -> two chips, one per time. A time inside a retrieved chunk can be
      // played; one outside every chunk (invented by the model) stays plain.
      return (
        <span key={key}>
          {part
            .slice(1, -1)
            .split(ONE_TIME)
            .filter((piece) => ONE_TIME.test(piece))
            .map((piece, j) => {
              const seconds = toSeconds(piece)
              return chunkAt(sources, seconds) ? (
                <button
                  key={j}
                  type="button"
                  className={chipLive}
                  title={`Play from ${piece}`}
                  onClick={() => onTime(seconds)}
                >
                  ▶ {piece}
                </button>
              ) : (
                <span key={j} className={chipDead} title="Not in the retrieved sources">
                  {piece}
                </span>
              )
            })}
        </span>
      )
    }
    const label = part.slice(1, -1)
    const page = Number(part.match(/\d+/)?.[0])
    // Sources arrive nearest first, so the first match is the best chunk on that page.
    const source = sources.find((s) => s.page_number === page)
    return source ? (
      <button
        key={key}
        type="button"
        className={chipLive}
        title={`Open ${label}`}
        onClick={() => onPage(source)}
      >
        {label}
      </button>
    ) : (
      <span key={key} className={chipDead} title="Not in the retrieved sources">
        {label}
      </span>
    )
  })
}

/** **bold** -> <strong>; everything else goes through the citation chips. */
function inline(text: string, h: Handlers, keyBase: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/).flatMap((piece, i) =>
    /^\*\*[^*]+\*\*$/.test(piece) ? (
      <strong key={`${keyBase}-b${i}`} className="font-semibold">
        {withCitations(piece.slice(2, -2), h, `${keyBase}-b${i}`)}
      </strong>
    ) : (
      withCitations(piece, h, `${keyBase}-t${i}`)
    ),
  )
}

/**
 * The model's answer as text: `* item` lines become bullets, `**x**` bold, and every
 * `[page N]` / `[mm:ss]` becomes a chip. A chip that matches a retrieved source is a button:
 * a page opens the PDF viewer, a time plays the video from that second.
 */
export function AnswerText({ text, ...handlers }: { text: string } & Handlers) {
  return (
    <div className="space-y-2 leading-7 text-zinc-800 dark:text-zinc-200">
      {text.split('\n').map((line, i) => {
        const bullet = /^\s*[*-]\s+(.*)$/.exec(line)
        if (bullet) {
          return (
            <div key={i} className="flex gap-2 pl-1">
              <span className="select-none text-zinc-400">•</span>
              <div className="min-w-0">{inline(bullet[1], handlers, `l${i}`)}</div>
            </div>
          )
        }
        return line.trim() === '' ? null : <p key={i}>{inline(line, handlers, `l${i}`)}</p>
      })}
    </div>
  )
}
