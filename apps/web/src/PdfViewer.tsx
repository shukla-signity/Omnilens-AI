// In-browser PDF viewer that outlines the region a source came from (ADR 0025).
//
// How the highlight lines up with the page:
//  - At ingest, Docling's box (PDF points, origin BOTTOM-left, y grows up) was converted to
//    fractions of the page with the origin at the TOP-left (`bbox_to_fractions` in the API).
//  - Here the page is drawn on a canvas inside a wrapper exactly as big as the canvas, and
//    the overlay is positioned with CSS percentages of that wrapper. 0.25 -> top: 25%.
//  So there is no pixel maths at all, and the box stays put at any width or zoom.

import { useEffect, useRef, useState } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import type { PdfSource } from './api'

// pdf.js parses PDFs in a Web Worker so a big file doesn't freeze the page. Vite sees this
// `new URL(..., import.meta.url)` pattern and copies the worker file into the build.
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url,
).toString()

type Props = {
  source: PdfSource
  onClose: () => void
}

/** Width of an element, kept up to date as the window resizes. */
function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return [ref, width] as const
}

// Mount it with key={source.chunk_id}: a new source then starts fresh on its own page.
export function PdfViewer({ source, onClose }: Props) {
  const [page, setPage] = useState(source.page_number)
  const [pageCount, setPageCount] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [frameRef, width] = useWidth<HTMLDivElement>()
  const boxRef = useRef<HTMLDivElement>(null)

  const box = page === source.page_number ? source.bbox : null

  return (
    <aside className="viewer" aria-label="Source viewer">
      <header className="viewer-bar">
        <strong title={source.filename}>{source.filename}</strong>
        <span className="muted">
          page {page}
          {pageCount !== null && ` of ${pageCount}`} · {source.kind}
        </span>
        <span className="spacer" />
        <button type="button" onClick={() => setPage((p) => p - 1)} disabled={page <= 1}>
          ‹
        </button>
        <button
          type="button"
          onClick={() => setPage((p) => p + 1)}
          disabled={pageCount === null || page >= pageCount}
        >
          ›
        </button>
        <button type="button" onClick={onClose} aria-label="Close viewer">
          ✕
        </button>
      </header>

      {page === source.page_number && !source.bbox && (
        <p className="muted">No region was recorded for this source, so the whole page is shown.</p>
      )}
      {error && (
        <p className="error" role="alert">
          Could not show the PDF: {error}
        </p>
      )}

      <div ref={frameRef} className="viewer-frame">
        <Document
          // The browser caches this URL (the API sends Cache-Control), so switching between
          // sources of the same document doesn't download the file again.
          file={`/api/documents/${source.document_id}/file`}
          onLoadSuccess={(pdf) => {
            setPageCount(pdf.numPages)
            setError(null)
          }}
          onLoadError={(err) => setError(err.message)}
          loading={<p className="muted">Loading PDF…</p>}
        >
          {width > 0 && (
            <div className="page-wrap">
              <Page
                pageNumber={page}
                width={width}
                // We only need the picture of the page; skipping these layers keeps it light.
                renderTextLayer={false}
                renderAnnotationLayer={false}
                onRenderSuccess={() =>
                  boxRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
                }
              />
              {box && (
                <div
                  ref={boxRef}
                  className={`bbox bbox-${source.kind}`}
                  style={{
                    left: `${box.l * 100}%`,
                    top: `${box.t * 100}%`,
                    width: `${(box.r - box.l) * 100}%`,
                    height: `${(box.b - box.t) * 100}%`,
                  }}
                />
              )}
            </div>
          )}
        </Document>
      </div>
    </aside>
  )
}
