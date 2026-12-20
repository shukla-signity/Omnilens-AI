// Plays the video a source came from, starting at the cited moment (ADR 0024).
//
// How "jump to second X" works: the <video> element streams the file from
// GET /documents/{id}/file. That endpoint answers HTTP Range requests (206 Partial Content),
// so the browser can ask for just the bytes around second X instead of downloading everything
// before it. Setting `video.currentTime = X` is all the seek needs.

import { useEffect, useRef } from 'react'
import { formatTime, type Source } from './api'

type Props = {
  source: Source // any chunk of the video: it only supplies the document and its name
  at: number // seconds to start from
  nonce: number // changes on every click, so clicking the SAME time again seeks again
  onClose: () => void
}

export function VideoPlayer({ source, at, nonce, onClose }: Props) {
  const ref = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    const video = ref.current
    if (!video) return
    const seek = () => {
      video.currentTime = at
      // The click that opened the player counts as the user gesture browsers require
      // before they allow playback with sound. If it still refuses, the controls remain.
      void video.play().catch(() => {})
    }
    // Before the file's header has loaded the browser doesn't know its length, and a seek
    // would be ignored: wait for `loadedmetadata`.
    if (video.readyState >= 1) seek()
    else video.addEventListener('loadedmetadata', seek, { once: true })
    return () => video.removeEventListener('loadedmetadata', seek)
  }, [at, nonce])

  return (
    <aside className="viewer" aria-label="Video player">
      <header className="viewer-bar">
        <strong title={source.filename}>{source.filename}</strong>
        <span className="muted">from {formatTime(at)}</span>
        <span className="spacer" />
        <button type="button" onClick={onClose} aria-label="Close player">
          ✕
        </button>
      </header>
      <div className="viewer-frame">
        <video
          ref={ref}
          className="player"
          controls
          // `metadata`: fetch only the header up front; the rest streams as it plays.
          preload="metadata"
          src={`/api/documents/${source.document_id}/file`}
        />
      </div>
    </aside>
  )
}
