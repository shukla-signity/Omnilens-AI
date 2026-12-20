import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  ask,
  listDocuments,
  uploadDocument,
  type AskEvent,
  type DocumentInfo,
  type Source,
  type Timings,
  formatTime,
  isPdfSource,
  type PdfSource,
} from './api'
import { VideoPlayer } from './VideoPlayer'

// pdf.js is large (~0.6 MB of JS plus its worker). Loading it lazily keeps it out of the
// first page load: the browser fetches it the first time a source is opened.
const PdfViewer = lazy(() => import('./PdfViewer').then((m) => ({ default: m.PdfViewer })))

/** What the right-hand panel shows: a PDF page with a highlight, or a video at a moment. */
type Viewing =
  | { kind: 'pdf'; source: PdfSource }
  | { kind: 'video'; source: Source; at: number; nonce: number }

type Answer = {
  question: string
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

const message = (err: unknown) => (err instanceof Error ? err.message : String(err))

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

/** The first retrieved video chunk whose span contains this second (1 s slack, like the API). */
function chunkAt(sources: Source[], seconds: number): Source | undefined {
  return sources.find(
    (s) => s.start_s !== null && s.end_s !== null && s.start_s - 1 <= seconds && seconds <= s.end_s,
  )
}

/**
 * Turn "[page 3]" and "[01:30]" in the answer into badges; everything else stays text. A badge
 * that matches a retrieved source becomes a button: a page opens the PDF viewer, a time opens
 * the video player at that second. A time inside a retrieved chunk is playable; one outside
 * every chunk (invented by the model) stays plain, like a page that was never retrieved.
 */
function renderAnswer(
  text: string,
  sources: Source[],
  openPage: (s: Source) => void,
  openTime: (seconds: number) => void,
) {
  return text.split(CITATION).map((part, i) => {
    if (!CITATION.test(part)) return part
    if (!/^\[pages?\s/i.test(part)) {
      // "[00:25, 00:45]" -> "[", button, ", ", button, "]": each time is its own button.
      return (
        <span key={i}>
          [
          {part
            .slice(1, -1)
            .split(ONE_TIME)
            .map((piece, j) => {
              if (!ONE_TIME.test(piece)) return piece
              const seconds = toSeconds(piece)
              return chunkAt(sources, seconds) ? (
                <button key={j} type="button" className="cite" onClick={() => openTime(seconds)}>
                  {piece}
                </button>
              ) : (
                <mark key={j} className="cite">
                  {piece}
                </mark>
              )
            })}
          ]
        </span>
      )
    }
    const page = Number(part.match(/\d+/)?.[0])
    // Sources arrive nearest first, so the first match is the best chunk on that page.
    const source = sources.find((s) => s.page_number === page)
    return source ? (
      <button key={i} type="button" className="cite" onClick={() => openPage(source)}>
        {part}
      </button>
    ) : (
      <mark key={i} className="cite">
        {part}
      </mark>
    )
  })
}

function App() {
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [docsError, setDocsError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadNote, setUploadNote] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [scope, setScope] = useState<number | null>(null) // null = all documents
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [viewing, setViewing] = useState<Viewing | null>(null) // what the side panel shows
  const abortRef = useRef<AbortController | null>(null)

  async function refreshDocs() {
    try {
      setDocs(await listDocuments())
      setDocsError(null)
    } catch (err) {
      setDocsError(message(err))
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    listDocuments(controller.signal)
      .then(setDocs)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setDocsError(message(err))
      })
    return () => controller.abort()
  }, [])

  // While any document is still being processed, re-check every 2 s (simple polling).
  const pending = docs.some((d) => d.status === 'queued' || d.status === 'processing')
  useEffect(() => {
    if (!pending) return
    const timer = setInterval(() => void refreshDocs(), 2000)
    return () => clearInterval(timer)
  }, [pending])

  async function onUpload(file: File | undefined) {
    if (!file) return
    setUploading(true)
    setUploadError(null)
    setUploadNote(null)
    try {
      const r = await uploadDocument(file)
      setUploadNote(
        r.already_uploaded
          ? `${r.filename} was already uploaded.`
          : `${r.filename} uploaded. Processing in the background…`,
      )
      await refreshDocs()
    } catch (err) {
      setUploadError(message(err))
    } finally {
      setUploading(false)
    }
  }

  // A PDF source opens the page viewer; a video source opens the player at its start.
  function openSource(s: Source) {
    if (isPdfSource(s)) setViewing({ kind: 'pdf', source: s })
    else playFrom(s, s.start_s ?? 0)
  }

  function playFrom(source: Source, at: number) {
    // nonce: a new value per click, so choosing the same time twice still seeks twice.
    setViewing((v) => ({ kind: 'video', source, at, nonce: (v?.kind === 'video' ? v.nonce : 0) + 1 }))
  }

  // A cited time: play the retrieved chunk that contains it, from exactly that second.
  function openTime(seconds: number) {
    const source = chunkAt(answer?.sources ?? [], seconds)
    if (source) playFrom(source, seconds)
  }

  async function onAsk(e: React.FormEvent) {
    e.preventDefault()
    const q = question.trim()
    if (!q || answer?.status === 'streaming') return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setAnswer({ question: q, text: '', sources: [], status: 'streaming',
      cited: [],
      invalid: [],
      citedTimes: [],
      invalidTimes: [],
    })
    setViewing(null)
    try {
      for await (const ev of ask(q, scope, controller.signal)) {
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
      setAnswer((a) => (a ? { ...a, status: 'error', error: message(err) } : a))
    }
  }

  return (
    <main className={viewing ? 'with-viewer' : ''}>
      <div className="content">
      <h1>OmniLens AI</h1>

      <section>
        <h2>Documents</h2>
        <label className="upload">
          <input
            type="file"
            accept="application/pdf,.pdf,video/mp4,.mp4"
            disabled={uploading}
            onChange={(e) => {
              void onUpload(e.target.files?.[0])
              e.target.value = '' // allow re-selecting the same file
            }}
          />
        </label>
        {uploading && <p>Uploading…</p>}
        {uploadNote && <p className="ok">{uploadNote}</p>}
        {uploadError && (
          <p className="error" role="alert">
            Upload failed: {uploadError}
          </p>
        )}
        {docsError && (
          <p className="error" role="alert">
            Could not load documents: {docsError}
          </p>
        )}
        {docs.length === 0 && !docsError && <p className="muted">No documents yet.</p>}
        <ul className="docs">
          {docs.map((d) => (
            <li key={d.id}>
              {d.filename}{' '}
              {d.status === 'ready' ? (
                <span className="muted">
                  ·{' '}
                  {d.media_type === 'video'
                    ? `video, ${formatTime(d.duration_s ?? 0)}`
                    : `${d.page_count} pages`}{' '}
                  · {d.chunk_count} chunks
                </span>
              ) : d.status === 'failed' ? (
                <span className="error">· failed: {d.error}</span>
              ) : (
                <span className="muted">· {d.status}…</span>
              )}
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h2>Ask</h2>
        <form onSubmit={onAsk}>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask a question about your documents…"
            rows={3}
            maxLength={1000}
          />
          <div className="row">
            <select
              value={scope ?? ''}
              onChange={(e) => setScope(e.target.value === '' ? null : Number(e.target.value))}
              aria-label="Search in"
            >
              <option value="">All documents</option>
              {docs
                .filter((d) => d.status === 'ready')
                .map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename}
                </option>
              ))}
            </select>
            <button type="submit" disabled={!question.trim() || answer?.status === 'streaming'}>
              {answer?.status === 'streaming' ? 'Answering…' : 'Ask'}
            </button>
          </div>
        </form>

        {answer && (
          <article className="answer">
            <h3>{answer.question}</h3>
            <p className="answer-text">
              {renderAnswer(answer.text, answer.sources, openSource, openTime)}
              {answer.status === 'streaming' && <span className="cursor">▍</span>}
            </p>
            {answer.status === 'error' && (
              <p className="error" role="alert">
                {answer.error}
              </p>
            )}
            {answer.invalid.length > 0 && (
              <p className="warn">
                Cited page(s) {answer.invalid.join(', ')} were not among the retrieved sources; treat
                with caution.
              </p>
            )}
            {answer.invalidTimes.length > 0 && (
              <p className="warn">
                Cited time(s) {answer.invalidTimes.map(formatTime).join(', ')} were not within the
                retrieved video sources; treat with caution.
              </p>
            )}
            {answer.timings && (
              <p className="muted">
                retrieval {answer.timings.retrieve} ms · first token {answer.timings.ttft ?? '–'} ms ·
                total {answer.timings.total} ms
              </p>
            )}
            {answer.sources.length > 0 && (
              <details open>
                <summary>Sources ({answer.sources.length})</summary>
                <ol className="sources">
                  {answer.sources.map((s) => (
                    <li
                      key={s.chunk_id}
                      className={[
                        s.page_number !== null && answer.cited.includes(s.page_number) ? 'cited' : '',
                        viewing?.source.chunk_id === s.chunk_id ? 'viewing' : '',
                      ].join(' ')}
                    >
                      <strong>
                        {s.filename},{' '}
                        {s.page_number !== null
                          ? `page ${s.page_number}`
                          : `at ${formatTime(s.start_s ?? 0)}`}
                      </strong>{' '}
                      <span className="muted">
                        {s.kind} · distance {s.distance}
                      </span>{' '}
                      <button type="button" className="link" onClick={() => openSource(s)}>
                        {s.page_number === null
                          ? `Play from ${formatTime(s.start_s ?? 0)}`
                          : s.bbox
                            ? 'Show region'
                            : 'Show page'}
                      </button>
                      <p>{s.content}</p>
                    </li>
                  ))}
                </ol>
              </details>
            )}
          </article>
        )}
      </section>
      </div>

      {viewing?.kind === 'pdf' && (
        <Suspense fallback={<aside className="viewer muted">Loading viewer…</aside>}>
          <PdfViewer
            key={viewing.source.chunk_id}
            source={viewing.source}
            onClose={() => setViewing(null)}
          />
        </Suspense>
      )}
      {viewing?.kind === 'video' && (
        <VideoPlayer
          // One player per video: switching citations of the same video just seeks.
          key={viewing.source.document_id}
          source={viewing.source}
          at={viewing.at}
          nonce={viewing.nonce}
          onClose={() => setViewing(null)}
        />
      )}
    </main>
  )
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

export default App
