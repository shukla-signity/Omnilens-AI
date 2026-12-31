import { useState, type ReactNode } from 'react'
import { formatTime, type DocumentInfo } from '../api'
import type { Notice } from '../hooks/useDocuments'
import {
  AudioIcon,
  CloseIcon,
  FileIcon,
  RefreshIcon,
  TrashIcon,
  UploadIcon,
  VideoIcon,
} from './Icons'

type Props = {
  docs: DocumentInfo[]
  loadError: string | null
  uploading: boolean
  notice: Notice | null
  scope: number | null // selected document id; null = all documents
  onScope: (id: number | null) => void
  onUpload: (file: File) => void
  onReprocess: (id: number) => void
  onDelete: (id: number) => void
  onNewVersion: (id: number, file: File) => void
  onDismissNotice: () => void
  chatList: ReactNode // the chat list, rendered under the logo
  inChat: boolean // a chat is open: picking a document starts a new chat with it
  account: { email: string; onLogout: () => void }
}

const STATUS = {
  queued: { label: 'Queued', badge: 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300' },
  processing: {
    label: 'Processing',
    badge: 'animate-pulse bg-amber-100 text-amber-700 dark:bg-amber-500/20 dark:text-amber-300',
  },
  ready: {
    label: 'Ready',
    badge: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300',
  },
  failed: { label: 'Failed', badge: 'bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-300' },
} as const

// What the file picker offers. The API decides from the bytes anyway (it ignores names).
export const ACCEPT =
  'application/pdf,.pdf,video/mp4,.mp4,.mov,video/webm,.webm,audio/mpeg,.mp3,audio/wav,.wav,audio/mp4,.m4a'

export function Sidebar({
  docs,
  loadError,
  uploading,
  notice,
  scope,
  onScope,
  onUpload,
  onReprocess,
  onDelete,
  onNewVersion,
  onDismissNotice,
  chatList,
  inChat,
  account,
}: Props) {
  const [dragging, setDragging] = useState(false)

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 px-4 pt-5 pb-4">
        <div className="flex size-8 items-center justify-center rounded-lg bg-accent text-sm font-bold text-white dark:bg-indigo-500">
          O
        </div>
        <span className="text-lg font-semibold tracking-tight">OmniLens AI</span>
      </div>

      {chatList}

      <div className="mx-4 my-4 border-t border-zinc-200 dark:border-zinc-800" />

      <div className="px-4">
        <label
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            const file = e.dataTransfer.files[0]
            if (file) onUpload(file)
          }}
          className={`flex cursor-pointer flex-col items-center gap-1 rounded-xl border-2 border-dashed px-3 py-5 text-center text-sm transition-colors ${
            dragging
              ? 'border-accent bg-accent-soft dark:border-indigo-400 dark:bg-indigo-500/10'
              : 'border-zinc-300 hover:border-accent hover:bg-zinc-50 dark:border-zinc-700 dark:hover:border-indigo-400 dark:hover:bg-zinc-900'
          } ${uploading ? 'pointer-events-none opacity-60' : ''}`}
        >
          <UploadIcon className="size-6 text-zinc-400" />
          <span className="font-medium">{uploading ? 'Uploading…' : 'Upload a file'}</span>
          <span className="text-xs text-zinc-500 dark:text-zinc-400">
            {inChat
              ? 'Drop a PDF, video or audio file to add it to this chat'
              : 'Drop a PDF, video (MP4, WebM) or audio (MP3, WAV, M4A) file'}
          </span>
          <input
            type="file"
            accept={ACCEPT}
            disabled={uploading}
            className="sr-only"
            onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) onUpload(file)
              e.target.value = '' // allow choosing the same file again
            }}
          />
        </label>

        {notice && (
          <p
            role={notice.tone === 'error' ? 'alert' : 'status'}
            className={`mt-3 flex items-start gap-2 rounded-lg px-3 py-2 text-xs ${
              notice.tone === 'error'
                ? 'bg-red-50 text-red-700 dark:bg-red-500/10 dark:text-red-300'
                : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300'
            }`}
          >
            <span className="flex-1">{notice.text}</span>
            <button
              type="button"
              aria-label="Dismiss"
              onClick={onDismissNotice}
              className="cursor-pointer opacity-60 hover:opacity-100"
            >
              <CloseIcon className="size-3.5" />
            </button>
          </p>
        )}
        {loadError && (
          <p role="alert" className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700 dark:bg-red-500/10 dark:text-red-300">
            Could not load documents: {loadError}
          </p>
        )}
      </div>

      <h2 className="px-4 pt-5 pb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase dark:text-zinc-400">
        Documents
      </h2>
      <p className="px-4 pb-2 text-xs text-zinc-500 dark:text-zinc-400">
        {inChat
          ? 'Pick one to start a new chat with it.'
          : 'Your next chat searches the selected document, or all of them.'}
      </p>
      <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-4">
        <li>
          <button
            type="button"
            aria-pressed={!inChat && scope === null}
            onClick={() => onScope(null)}
            className={`w-full cursor-pointer rounded-lg px-3 py-2 text-left text-sm font-medium transition-colors ${
              !inChat && scope === null
                ? 'bg-accent-soft text-accent dark:bg-indigo-500/15 dark:text-indigo-300'
                : 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900'
            }`}
          >
            All documents
          </button>
        </li>
        {docs.length === 0 && !loadError && (
          <li className="px-3 py-2 text-sm text-zinc-400">No documents yet.</li>
        )}
        {docs.filter((d) => !d.superseded).map((d) => {
          const status = STATUS[d.status]
          const selected = !inChat && scope === d.id
          const Icon =
            d.media_type === 'video' ? VideoIcon : d.media_type === 'audio' ? AudioIcon : FileIcon
          const meta =
            d.media_type === 'pdf'
              ? `${d.page_count ?? '?'} pages`
              : `${d.media_type} · ${formatTime(d.duration_s ?? 0)}`
          return (
            <li key={d.id} className="group relative">
              <button
                type="button"
                aria-pressed={selected}
                disabled={d.status !== 'ready'}
                onClick={() => onScope(selected ? null : d.id)}
                className={`flex w-full items-start gap-3 rounded-lg px-3 py-2 text-left transition-colors ${
                  selected
                    ? 'bg-accent-soft dark:bg-indigo-500/15'
                    : 'hover:bg-zinc-100 dark:hover:bg-zinc-900'
                } ${d.status === 'ready' ? 'cursor-pointer' : 'cursor-default'}`}
              >
                <Icon className="mt-0.5 size-4 shrink-0 text-zinc-400" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium" title={d.filename}>
                    {d.filename}
                  </span>
                  <span className="mt-0.5 flex items-center gap-2 text-xs text-zinc-500 dark:text-zinc-400">
                    <span className={`rounded-full px-1.5 py-px font-medium ${status.badge}`}>
                      {status.label}
                    </span>
                    {d.version > 1 && (
                      <span
                        className="rounded-full bg-zinc-100 px-1.5 py-px font-medium text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"
                        title="Older versions are kept so old citations still open"
                      >
                        v{d.version}
                      </span>
                    )}
                    {d.status === 'ready' && (
                      <span>
                        {meta} · {d.chunk_count} chunks
                      </span>
                    )}
                  </span>
                  {d.status === 'failed' && d.error && (
                    <span className="mt-1 block text-xs text-red-600 dark:text-red-400">{d.error}</span>
                  )}
                  {d.status === 'queued' && d.error && (
                    <span className="mt-1 block text-xs text-amber-600 dark:text-amber-400">{d.error}</span>
                  )}
                </span>
              </button>
              {d.status !== 'processing' && (
                <div className="absolute top-2 right-2 flex gap-0.5 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
                  {(d.status === 'ready' || d.status === 'failed') && (
                    <button
                      type="button"
                      title="Process this file again"
                      aria-label={`Reprocess ${d.filename}`}
                      onClick={() => onReprocess(d.id)}
                      className="cursor-pointer rounded-md p-1 text-zinc-400 hover:bg-zinc-200 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
                    >
                      <RefreshIcon className="size-4" />
                    </button>
                  )}
                  {d.status === 'ready' && (
                    <label
                      title="Upload a new version (only changed pages are processed)"
                      className="cursor-pointer rounded-md p-1 text-zinc-400 hover:bg-zinc-200 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
                    >
                      <UploadIcon className="size-4" />
                      <span className="sr-only">Upload a new version of {d.filename}</span>
                      <input
                        type="file"
                        accept={ACCEPT}
                        className="sr-only"
                        onChange={(e) => {
                          const file = e.target.files?.[0]
                          if (file) onNewVersion(d.id, file)
                          e.target.value = ''
                        }}
                      />
                    </label>
                  )}
                  <button
                    type="button"
                    title="Delete this file"
                    aria-label={`Delete ${d.filename}`}
                    onClick={() => {
                      const ok = window.confirm(
                        `Delete "${d.filename}"?\n\nIt is removed from every chat that uses it. Old answers keep their text, but their citations can no longer open it. This cannot be undone.`,
                      )
                      if (ok) onDelete(d.id)
                    }}
                    className="cursor-pointer rounded-md p-1 text-zinc-400 hover:bg-zinc-200 hover:text-red-600 dark:hover:bg-zinc-800"
                  >
                    <TrashIcon className="size-4" />
                  </button>
                </div>
              )}
            </li>
          )
        })}
      </ul>

      <div className="flex items-center gap-2 border-t border-zinc-200 px-4 py-3 text-xs dark:border-zinc-800">
        <span className="min-w-0 flex-1 truncate text-zinc-500 dark:text-zinc-400" title={account.email}>
          {account.email}
        </span>
        <button
          type="button"
          onClick={account.onLogout}
          className="cursor-pointer rounded-md px-2 py-1 font-medium text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900"
        >
          Log out
        </button>
      </div>
    </div>
  )
}
