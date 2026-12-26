import { useCallback, useEffect, useState } from 'react'
import {
  deleteDocument,
  errorText,
  listDocuments,
  reprocessDocument,
  uploadDocument,
  type DocumentInfo,
  type UploadResult,
  uploadVersion,
} from '../api'

export type Notice = { tone: 'ok' | 'error'; text: string }

/** The document list: loading it, polling while files are processed, upload, reprocess. */
export function useDocuments() {
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)

  const refresh = useCallback(async () => {
    try {
      setDocs(await listDocuments())
      setLoadError(null)
    } catch (err) {
      setLoadError(errorText(err))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    listDocuments(controller.signal)
      .then(setDocs)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setLoadError(errorText(err))
      })
    return () => controller.abort()
  }, [])

  // While any document is still being processed, re-check every 2 s (simple polling).
  const pending = docs.some((d) => d.status === 'queued' || d.status === 'processing')
  useEffect(() => {
    if (!pending) return
    const timer = setInterval(() => void refresh(), 2000)
    return () => clearInterval(timer)
  }, [pending, refresh])

  /** Upload a file, optionally straight into a chat. Returns the document, or null on failure. */
  const upload = useCallback(
    async (file: File, conversationId?: number): Promise<UploadResult | null> => {
      setUploading(true)
      setNotice(null)
      try {
        const r = await uploadDocument(file, conversationId)
        setNotice({
          tone: 'ok',
          text: r.already_uploaded
            ? `${r.filename} was already uploaded.`
            : `${r.filename} uploaded. Processing in the background…`,
        })
        await refresh()
        return r
      } catch (err) {
        setNotice({ tone: 'error', text: `Upload failed: ${errorText(err)}` })
        return null
      } finally {
        setUploading(false)
      }
    },
    [refresh],
  )

  const reprocess = useCallback(
    async (id: number) => {
      setNotice(null)
      try {
        await reprocessDocument(id)
        await refresh()
      } catch (err) {
        setNotice({ tone: 'error', text: `Could not reprocess: ${errorText(err)}` })
      }
    },
    [refresh],
  )

  /** Upload a new version of document `id`. */
  const uploadNewVersion = useCallback(
    async (id: number, file: File) => {
      setUploading(true)
      setNotice(null)
      try {
        const r = await uploadVersion(id, file)
        setNotice({
          tone: 'ok',
          text: `${r.filename} uploaded as version ${r.version}. Only changed pages are processed; chats switch to it when it is ready.`,
        })
        await refresh()
      } catch (err) {
        setNotice({ tone: 'error', text: `New version failed: ${errorText(err)}` })
      } finally {
        setUploading(false)
      }
    },
    [refresh],
  )

  /** Delete a document. Returns true when it is gone. */
  const remove = useCallback(
    async (id: number): Promise<boolean> => {
      setNotice(null)
      const name = docs.find((d) => d.id === id)?.filename ?? 'The document'
      try {
        await deleteDocument(id)
        setDocs((all) => all.filter((d) => d.id !== id))
        setNotice({ tone: 'ok', text: `${name} was deleted.` })
        return true
      } catch (err) {
        setNotice({ tone: 'error', text: `Could not delete: ${errorText(err)}` })
        await refresh()
        return false
      }
    },
    [docs, refresh],
  )

  return {
    docs,
    loadError,
    uploading,
    notice,
    dismissNotice: () => setNotice(null),
    upload,
    reprocess,
    remove,
    uploadNewVersion,
  }
}
