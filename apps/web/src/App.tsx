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

// pdf.js is large (~0.6 MB of JS plus its worker). Loading it lazily keeps it out of the
// first page load: the browser fetches it the first time a source is opened.
const PdfViewer = lazy(() => import('./PdfViewer').then((m) => ({ default: m.PdfViewer })))

type Answer = {
  question: string
  text: string
  sources: Source[]
  status: 'streaming' | 'done' | 'error'
  cited: number[]
  invalid: number[]
  timings?: Timings
  error?: string
}

const message = (err: unknown) => (err instanceof Error ? err.message : String(err))

/**
 * Turn "[page 3]" in the answer into a badge; everything else stays text. A badge whose page
 * matches a retrieved source becomes a button that opens that source in the viewer.
 */
function renderAnswer(text: string, sources: Source[], open: (s: Source) => void) {
  return text.split(/(\[pages?\s+\d+(?:\s*(?:[,\-–&]|and)\s*\d+)*\])/i).map((part, i) => {
    if (!/^\[pages?\s/i.test(part)) return part
    const page = Number(part.match(/\d+/)?.[0])
    // Sources arrive nearest first, so the first match is the best chunk on that page.
    const source = sources.find((s) => s.page_number === page)
    return source ? (
      <button key={i} type="button" className="cite" onClick={() => open(source)}>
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
  const [viewing, setViewing] = useState<PdfSource | null>(null) // source shown in the PDF viewer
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

  // Only sources on a PDF page can be shown in the viewer (video has its own player, step 7).
  function openSource(s: Source) {
    if (isPdfSource(s)) setViewing(s)
  }

  async function onAsk(e: React.FormEvent) {
    e.preventDefault()
    const q = question.trim()
    if (!q || answer?.status === 'streaming') return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setAnswer({ question: q, text: '', sources: [], status: 'streaming', cited: [], invalid: [] })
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
              {renderAnswer(answer.text, answer.sources, openSource)}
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
                        viewing?.chunk_id === s.chunk_id ? 'viewing' : '',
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
                      {s.page_number !== null && (
                        <button type="button" className="link" onClick={() => openSource(s)}>
                          {s.bbox ? 'Show region' : 'Show page'}
                        </button>
                      )}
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

      {viewing && (
        <Suspense fallback={<aside className="viewer muted">Loading viewer…</aside>}>
          <PdfViewer key={viewing.chunk_id} source={viewing} onClose={() => setViewing(null)} />
        </Suspense>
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
        timings: ev.timings_ms,
      }
    case 'error':
      return { ...a, status: 'error', error: ev.message }
  }
}

export default App
