import { useCallback, useEffect, useState } from 'react'
import {
  deleteConversation,
  errorText,
  listConversations,
  renameConversation,
  type Conversation,
} from '../api'

/** The chat list in the sidebar, newest activity first (the API orders it). */
export function useConversations() {
  const [chats, setChats] = useState<Conversation[]>([])
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setChats(await listConversations())
      setError(null)
    } catch (err) {
      setError(errorText(err))
    }
  }, [])

  // First load, with the same abort-on-unmount pattern as useDocuments.
  useEffect(() => {
    const controller = new AbortController()
    listConversations(controller.signal)
      .then(setChats)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorText(err))
      })
    return () => controller.abort()
  }, [])

  const remove = useCallback(async (id: number) => {
    setChats((all) => all.filter((c) => c.id !== id)) // optimistic: it is gone at once
    try {
      await deleteConversation(id)
    } catch (err) {
      setError(errorText(err))
      void refresh()
    }
  }, [refresh])

  const rename = useCallback(async (id: number, title: string) => {
    try {
      const updated = await renameConversation(id, title)
      setChats((all) => all.map((c) => (c.id === id ? updated : c)))
    } catch (err) {
      setError(errorText(err))
    }
  }, [])

  return { chats, error, refresh, remove, rename }
}
