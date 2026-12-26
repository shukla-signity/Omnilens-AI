import { useEffect, useRef, useState } from 'react'
import type { DocumentInfo } from '../api'
import { ACCEPT } from './Sidebar'
import { CloseIcon, PlusIcon, UploadIcon } from './Icons'

type Props = {
  scopeDocs: DocumentInfo[] | null // null = all documents (no chat yet, nothing selected)
  inChat: boolean
  allDocs: DocumentInfo[]
  uploading: boolean
  onClearScope: () => void
  onAttach: (id: number) => void
  onDetach: (id: number) => void
  onUpload: (file: File) => void
}

const CHIP =
  'inline-flex max-w-full items-center gap-1 rounded-full bg-accent-soft py-0.5 pr-1 pl-2.5 font-medium text-accent dark:bg-indigo-500/20 dark:text-indigo-300'

/**
 * "Searching in": what the next question may search. Inside a chat it is the chat's own
 * document set (the workspace), which the user can grow or shrink here; the API enforces it.
 */
export function ScopeBar({
  scopeDocs,
  inChat,
  allDocs,
  uploading,
  onClearScope,
  onAttach,
  onDetach,
  onUpload,
}: Props) {
  const [open, setOpen] = useState(false)
  const menu = useRef<HTMLDivElement>(null)
  const inScope = new Set((scopeDocs ?? []).map((d) => d.id))
  const addable = allDocs.filter((d) => d.status === 'ready' && !d.superseded && !inScope.has(d.id))

  // Close the menu on a click outside it or on Escape.
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (!menu.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
      <span className="mr-1">Searching in</span>
      {scopeDocs === null ? (
        <span className="font-medium">all documents</span>
      ) : scopeDocs.length === 0 ? (
        <span className="font-medium text-amber-600 dark:text-amber-400">no documents</span>
      ) : (
        scopeDocs.map((d) => (
          <span key={d.id} className={CHIP}>
            <span className="truncate" title={d.filename}>
              {d.filename}
            </span>
            {d.status !== 'ready' && <span className="animate-pulse opacity-70">· {d.status}</span>}
            <button
              type="button"
              aria-label={inChat ? `Remove ${d.filename} from this chat` : 'Search all documents'}
              onClick={() => (inChat ? onDetach(d.id) : onClearScope())}
              className="shrink-0 cursor-pointer rounded-full p-0.5 hover:bg-accent/15"
            >
              <CloseIcon className="size-3" />
            </button>
          </span>
        ))
      )}

      {inChat && (
        <div ref={menu} className="relative">
          <button
            type="button"
            aria-haspopup="menu"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
            className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-dashed border-zinc-300 px-2 py-0.5 font-medium hover:border-accent hover:text-accent dark:border-zinc-700 dark:hover:border-indigo-400 dark:hover:text-indigo-300"
          >
            <PlusIcon className="size-3" />
            Add
          </button>
          {open && (
            <div
              role="menu"
              aria-label="Add a document to this chat"
              className="absolute bottom-full left-0 z-20 mb-2 w-72 rounded-xl border border-zinc-200 bg-white p-1 text-sm shadow-lg dark:border-zinc-800 dark:bg-zinc-900"
            >
              <label
                className={`flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 font-medium text-accent hover:bg-zinc-100 dark:text-indigo-300 dark:hover:bg-zinc-800 ${
                  uploading ? 'pointer-events-none opacity-60' : ''
                }`}
              >
                <UploadIcon className="size-4" />
                {uploading ? 'Uploading…' : 'Upload a new file…'}
                <input
                  type="file"
                  accept={ACCEPT}
                  className="sr-only"
                  disabled={uploading}
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) onUpload(file)
                    e.target.value = ''
                    setOpen(false)
                  }}
                />
              </label>
              {addable.length > 0 && (
                <p className="px-3 pt-2 pb-1 text-xs text-zinc-400">Or add one you uploaded before</p>
              )}
              <div className="max-h-56 overflow-y-auto">
                {addable.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      onAttach(d.id)
                      setOpen(false)
                    }}
                    className="block w-full cursor-pointer truncate rounded-lg px-3 py-2 text-left text-zinc-700 hover:bg-zinc-100 dark:text-zinc-200 dark:hover:bg-zinc-800"
                    title={d.filename}
                  >
                    {d.filename}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
