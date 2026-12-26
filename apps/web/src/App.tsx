import { lazy, Suspense, useEffect, useState } from 'react'
import {
  attachDocuments,
  chunkAt,
  createConversation,
  detachDocument,
  type Conversation,
  errorText,
  isPdfSource,
  type PdfSource,
  type RetrievalMode,
  type Source,
} from './api'
import { Chat } from './components/Chat'
import { ChatList } from './components/ChatList'
import { MenuIcon } from './components/Icons'
import { Sidebar } from './components/Sidebar'
import { useConversations } from './hooks/useConversations'
import { useDocuments } from './hooks/useDocuments'
import { chatPath, navigate, useRoute } from './hooks/useRoute'
import { useThread } from './hooks/useThread'
import { VideoPlayer } from './VideoPlayer'

// pdf.js is large (~0.6 MB of JS plus its worker). Loading it lazily keeps it out of the
// first page load: the browser fetches it the first time a source is opened.
const PdfViewer = lazy(() => import('./PdfViewer').then((m) => ({ default: m.PdfViewer })))

/** What the right-hand panel shows: a PDF page with a highlight, or a video at a moment. */
type Viewing =
  | { kind: 'pdf'; source: PdfSource }
  | { kind: 'video'; source: Source; at: number; nonce: number }

function App({ email, onLogout }: { email: string; onLogout: () => void }) {
  const {
    docs,
    loadError,
    uploading,
    notice,
    dismissNotice,
    upload,
    reprocess,
    remove,
    uploadNewVersion,
  } = useDocuments()
  const route = useRoute()
  const chatId = route.name === 'chat' ? route.id : null
  const thread = useThread(chatId)
  const chats = useConversations()
  const { answers, submit, streaming } = thread
  // Before a chat exists: which document(s) the new chat will get. null = all ready ones.
  const [scope, setScope] = useState<number | null>(null)
  const [startError, setStartError] = useState<string | null>(null)
  const [mode, setMode] = useState<RetrievalMode>('dense')
  const [viewing, setViewing] = useState<Viewing | null>(null)
  const [docsOpen, setDocsOpen] = useState(false) // the sidebar drawer, on narrow screens only

  // The documents the next question searches. Inside a chat: the chat's own set (the API
  // enforces it; this is only the label). Before a chat: what the new chat will be given.
  const scopeDocs =
    chatId !== null
      ? docs.filter((d) => thread.chat?.document_ids.includes(d.id))
      : scope === null
        ? null
        : docs.filter((d) => d.id === scope)

  // Leaving or switching chats closes the side panel: its source belonged to the old chat.
  // (Reset while rendering, not in an effect: see useThread.)
  const [shownChat, setShownChat] = useState(chatId)
  if (shownChat !== chatId) {
    setShownChat(chatId)
    setViewing(null)
    setStartError(null)
  }

  // A new version becoming ready moves chats to it on the server (ADR 0035). When that
  // happens, re-read the open chat so its "Searching in" chips show the new version.
  const readyVersions = docs
    .filter((d) => d.status === 'ready' && d.version_of !== null)
    .map((d) => d.id)
    .join(',')
  const refreshOpenChat = thread.refreshChat
  useEffect(() => {
    if (chatId !== null && readyVersions) void refreshOpenChat(chatId)
  }, [chatId, readyVersions, refreshOpenChat])

  // When a stream finishes, the chat list's order and titles may have changed.
  const refreshChats = chats.refresh
  useEffect(() => {
    if (!streaming) void refreshChats()
  }, [streaming, refreshChats])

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

  // A time chip in an answer: play that turn's retrieved chunk that contains that second.
  function seekTime(seconds: number, sources: Source[]) {
    const source = chunkAt(sources, seconds)
    if (source) seek(source, seconds)
  }

  async function onAsk(question: string) {
    setViewing(null)
    if (chatId !== null) {
      void submit(chatId, question, mode)
      return
    }
    // The first question creates the chat. Its documents are fixed now: the selected one, or
    // every ready document. (Step 6 adds attaching more later.)
    const ids = scope !== null ? [scope] : docs.filter((d) => d.status === 'ready').map((d) => d.id)
    try {
      const created = await createConversation(ids)
      thread.setChat({ ...created, messages: [] })
      navigate(chatPath(created.id))
      void submit(created.id, question, mode, true)
    } catch (err) {
      setStartError(errorText(err))
    }
  }

  // Inside a chat: change its document set. The API answers with the updated chat.
  function applyChat(updated: Conversation) {
    thread.setChat((c) => (c && c.id === updated.id ? { ...c, ...updated } : c))
  }

  async function changeDocs(change: () => Promise<Conversation>) {
    try {
      applyChat(await change())
    } catch (err) {
      setStartError(errorText(err))
    }
  }

  // Upload: inside a chat the file joins it at once; otherwise it is just added to the library.
  async function onUpload(file: File) {
    const doc = await upload(file, chatId ?? undefined)
    if (doc && chatId !== null) {
      thread.setChat((c) =>
        c && c.id === chatId && !c.document_ids.includes(doc.id)
          ? { ...c, document_ids: [...c.document_ids, doc.id] }
          : c,
      )
    }
  }

  // Deleting a document also unlinks it from every chat (the API cascades). Mirror that here
  // so the open chat's chips and the side panel don't point at something that is gone.
  async function onDeleteDoc(id: number) {
    if (!(await remove(id))) return
    thread.setChat((c) =>
      c ? { ...c, document_ids: c.document_ids.filter((d) => d !== id) } : c,
    )
    setViewing((v) => (v?.source.document_id === id ? null : v))
    if (scope === id) setScope(null)
  }

  function goHome(selected: number | null = null) {
    setScope(selected)
    navigate('/')
    setDocsOpen(false)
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
        aria-label="Chats and documents"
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
          inChat={chatId !== null}
          onScope={(id) => goHome(id)}
          chatList={
            <ChatList
              chats={chats.chats}
              activeId={chatId}
              error={chats.error}
              onNew={() => goHome()}
              onOpen={(id) => {
                navigate(chatPath(id))
                setDocsOpen(false)
              }}
              onDelete={(id) => {
                void chats.remove(id)
                if (id === chatId) navigate('/', { replace: true })
              }}
            />
          }
          onUpload={(file) => void onUpload(file)}
          onReprocess={(id) => void reprocess(id)}
          onDelete={(id) => void onDeleteDoc(id)}
          onNewVersion={(id, file) => void uploadNewVersion(id, file)}
          onDismissNotice={dismissNotice}
          account={{ email, onLogout }}
        />
      </aside>

      {/* Centre: the conversation. */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-zinc-200 px-4 py-2 md:hidden dark:border-zinc-800">
          <button
            type="button"
            aria-label="Open chats and documents"
            onClick={() => setDocsOpen(true)}
            className="flex size-9 cursor-pointer items-center justify-center rounded-lg text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900"
          >
            <MenuIcon className="size-5" />
          </button>
          <span className="min-w-0 truncate font-semibold">
            {thread.chat?.title ?? 'OmniLens AI'}
          </span>
        </header>
        <div className="min-h-0 flex-1">
          <Chat
            answers={answers}
            streaming={streaming}
            loading={thread.loading}
            loadError={thread.loadError ?? startError}
            scopeDocs={scopeDocs}
            inChat={chatId !== null}
            allDocs={docs}
            uploading={uploading}
            onAttach={(id) => chatId !== null && void changeDocs(() => attachDocuments(chatId, [id]))}
            onDetach={(id) => chatId !== null && void changeDocs(() => detachDocument(chatId, id))}
            onUpload={(file) => void onUpload(file)}
            hasReadyDocs={docs.some((d) => d.status === 'ready')}
            activeChunkId={viewing?.source.chunk_id ?? null}
            mode={mode}
            onModeChange={setMode}
            onAsk={(q) => void onAsk(q)}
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
              audio={docs.find((d) => d.id === viewing.source.document_id)?.media_type === 'audio'}
              onClose={() => setViewing(null)}
            />
          )}
        </section>
      )}
    </div>
  )
}

export default App
