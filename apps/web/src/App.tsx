import { lazy, Suspense, useState } from 'react'
import { chunkAt, isPdfSource, type PdfSource, type RetrievalMode, type Source } from './api'
import { Chat } from './components/Chat'
import { MenuIcon } from './components/Icons'
import { Sidebar } from './components/Sidebar'
import { useAsk } from './hooks/useAsk'
import { useDocuments } from './hooks/useDocuments'
import { VideoPlayer } from './VideoPlayer'

// pdf.js is large (~0.6 MB of JS plus its worker). Loading it lazily keeps it out of the
// first page load: the browser fetches it the first time a source is opened.
const PdfViewer = lazy(() => import('./PdfViewer').then((m) => ({ default: m.PdfViewer })))

/** What the right-hand panel shows: a PDF page with a highlight, or a video at a moment. */
type Viewing =
  | { kind: 'pdf'; source: PdfSource }
  | { kind: 'video'; source: Source; at: number; nonce: number }

function App() {
  const { docs, loadError, uploading, notice, dismissNotice, upload, reprocess } = useDocuments()
  const { answer, submit, streaming } = useAsk()
  const [scope, setScope] = useState<number | null>(null) // null = all documents
  const [mode, setMode] = useState<RetrievalMode>('dense')
  const [viewing, setViewing] = useState<Viewing | null>(null)
  const [docsOpen, setDocsOpen] = useState(false) // the sidebar drawer, on narrow screens only

  const scopeDoc = docs.find((d) => d.id === scope) ?? null

  // A PDF source opens the page viewer at its region.
  function openPage(s: Source) {
    if (isPdfSource(s)) setViewing({ kind: 'pdf', source: s })
  }

  // Play a video source from a given second. `nonce` changes on every click, so choosing the
  // same time twice still seeks twice.
  function seek(source: Source, seconds: number) {
    setViewing((v) => ({
      kind: 'video',
      source,
      at: seconds,
      nonce: (v?.kind === 'video' ? v.nonce : 0) + 1,
    }))
  }

  // A time chip in the answer: play the retrieved chunk that contains that second.
  function seekTime(seconds: number) {
    const source = chunkAt(answer?.sources ?? [], seconds)
    if (source) seek(source, seconds)
  }

  function onAsk(question: string) {
    setViewing(null)
    void submit(question, scope, mode)
  }

  return (
    <div className="flex h-dvh overflow-hidden bg-slate-50 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      {/* Left: documents. A fixed drawer below md, a normal column from md up. */}
      {docsOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/40 md:hidden"
          onClick={() => setDocsOpen(false)}
          aria-hidden="true"
        />
      )}
      <aside
        aria-label="Documents"
        className={`fixed inset-y-0 left-0 z-50 w-72 shrink-0 border-r border-zinc-200 bg-white transition-transform md:static md:z-auto md:translate-x-0 dark:border-zinc-800 dark:bg-zinc-950 ${
          docsOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <Sidebar
          docs={docs}
          loadError={loadError}
          uploading={uploading}
          notice={notice}
          scope={scope}
          onScope={(id) => {
            setScope(id)
            setDocsOpen(false)
          }}
          onUpload={(file) => void upload(file)}
          onReprocess={(id) => void reprocess(id)}
          onDismissNotice={dismissNotice}
        />
      </aside>

      {/* Centre: the conversation. */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-zinc-200 px-4 py-2 md:hidden dark:border-zinc-800">
          <button
            type="button"
            aria-label="Open documents"
            onClick={() => setDocsOpen(true)}
            className="flex size-9 cursor-pointer items-center justify-center rounded-lg text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900"
          >
            <MenuIcon className="size-5" />
          </button>
          <span className="font-semibold">OmniLens AI</span>
        </header>
        <div className="min-h-0 flex-1">
          <Chat
            answer={answer}
            streaming={streaming}
            scopeDoc={scopeDoc}
            hasReadyDocs={docs.some((d) => d.status === 'ready')}
            activeChunkId={viewing?.source.chunk_id ?? null}
            mode={mode}
            onModeChange={setMode}
            onAsk={onAsk}
            onClearScope={() => setScope(null)}
            onOpenPage={openPage}
            onSeek={seek}
            onSeekTime={seekTime}
          />
        </div>
      </main>

      {/* Right: the cited PDF page or video. A full-screen sheet below lg, a column from lg up. */}
      {viewing && (
        <section className="fixed inset-0 z-30 bg-white lg:static lg:z-auto lg:w-[34rem] lg:shrink-0 lg:border-l lg:border-zinc-200 xl:w-[42rem] dark:bg-zinc-950 lg:dark:border-zinc-800">
          {viewing.kind === 'pdf' ? (
            <Suspense fallback={<p className="p-4 text-sm text-zinc-500">Loading viewer…</p>}>
              <PdfViewer
                key={viewing.source.chunk_id}
                source={viewing.source}
                onClose={() => setViewing(null)}
              />
            </Suspense>
          ) : (
            <VideoPlayer
              // One player per video: switching citations of the same video just seeks.
              key={viewing.source.document_id}
              source={viewing.source}
              at={viewing.at}
              nonce={viewing.nonce}
              onClose={() => setViewing(null)}
            />
          )}
        </section>
      )}
    </div>
  )
}

export default App
