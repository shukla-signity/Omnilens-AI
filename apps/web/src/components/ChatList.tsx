import type { Conversation } from '../api'
import { ChatIcon, PlusIcon, TrashIcon } from './Icons'

type Props = {
  chats: Conversation[]
  activeId: number | null
  error: string | null
  onNew: () => void
  onOpen: (id: number) => void
  onDelete: (id: number) => void
}

/** "When" for a chat in the list: a time today, a date before that. */
function when(iso: string): string {
  const d = new Date(iso)
  const today = new Date().toDateString() === d.toDateString()
  return today
    ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString([], { day: 'numeric', month: 'short' })
}

/** The sidebar's chats: each one is a workspace with its own history and documents. */
export function ChatList({ chats, activeId, error, onNew, onOpen, onDelete }: Props) {
  return (
    <nav aria-label="Chats" className="flex min-h-0 flex-col">
      <div className="px-4">
        <button
          type="button"
          onClick={onNew}
          className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-accent px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-700 dark:bg-indigo-500 dark:hover:bg-indigo-400"
        >
          <PlusIcon className="size-4" />
          New chat
        </button>
      </div>
      <h2 className="px-4 pt-4 pb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase dark:text-zinc-400">
        Chats
      </h2>
      {error && (
        <p role="alert" className="mx-4 mb-2 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </p>
      )}
      <ul className="max-h-56 space-y-0.5 overflow-y-auto px-2">
        {chats.length === 0 && !error && (
          <li className="px-3 py-1.5 text-sm text-zinc-400">No chats yet.</li>
        )}
        {chats.map((c) => {
          const active = c.id === activeId
          return (
            <li key={c.id} className="group relative">
              <button
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => onOpen(c.id)}
                className={`flex w-full cursor-pointer items-center gap-2 rounded-lg py-1.5 pr-9 pl-3 text-left text-sm transition-colors ${
                  active
                    ? 'bg-accent-soft font-medium text-accent dark:bg-indigo-500/15 dark:text-indigo-300'
                    : 'text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-900'
                }`}
              >
                <ChatIcon className="size-4 shrink-0 opacity-60" />
                <span className="min-w-0 flex-1 truncate" title={c.title}>
                  {c.title}
                </span>
                <span className="shrink-0 text-xs text-zinc-400 group-hover:invisible group-focus-within:invisible">
                  {when(c.updated_at)}
                </span>
              </button>
              <button
                type="button"
                aria-label={`Delete chat ${c.title}`}
                title="Delete chat (its documents stay)"
                onClick={() => {
                  if (window.confirm(`Delete "${c.title}"? Its documents are kept.`)) onDelete(c.id)
                }}
                className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer rounded-md p-1 text-zinc-400 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100 hover:bg-zinc-200 hover:text-red-600 dark:hover:bg-zinc-800"
              >
                <TrashIcon className="size-4" />
              </button>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
