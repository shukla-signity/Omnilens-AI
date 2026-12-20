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
import { ChevronLeftIcon, ChevronRightIcon, CloseIcon } from './components/Icons'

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

// The highlight colour follows the kind of chunk, so a table looks different from a figure.
const BOX: Record<string, string> = {
  text: 'border-amber-500 bg-amber-400/20',
  table: 'border-blue-600 bg-blue-500/15',
  figure: 'border-violet-600 bg-violet-500/15',
  scan: 'border-violet-600 bg-violet-500/15',
}

const iconButton =
  'flex size-8 cursor-pointer items-center justify-center rounded-lg text-zinc-500 transition-colors hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent dark:text-zinc-400 dark:hover:bg-zinc-800'

// Mount it with key={source.chunk_id}: a new source then starts fresh on its own page.
export function PdfViewer({ source, onClose }: Props) {
  const [page, setPage] = useState(source.page_number)
  const [pageCount, setPageCount] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [frameRef, width] = useWidth<HTMLDivElement>()
  const boxRef = useRef<HTMLDivElement>(null)

  const box = page === source.page_number ? source.bbox : null

  return (
    <aside aria-label="Source viewer" className="flex h-full min-h-0 flex-col">
      <header className="flex items-center gap-2 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold" title={source.filename}>
            {source.filename}
          </p>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            page {page}
            {pageCount !== null && ` of ${pageCount}`} · {source.kind}
          </p>
        </div>
        <button
          type="button"
          className={iconButton}
          aria-label="Previous page"
          onClick={() => setPage((p) => p - 1)}
          disabled={page <= 1}
        >
          <ChevronLeftIcon className="size-4" />
        </button>
        <button
          type="button"
          className={iconButton}
          aria-label="Next page"
          onClick={() => setPage((p) => p + 1)}
          disabled={pageCount === null || page >= pageCount}
        >
          <ChevronRightIcon className="size-4" />
        </button>
        <button type="button" className={iconButton} onClick={onClose} aria-label="Close viewer">
          <CloseIcon className="size-4" />
        </button>
      </header>

      {page === source.page_number && !source.bbox && (
        <p className="mx-4 mt-3 rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-600 dark:bg-zinc-900 dark:text-zinc-400">
          No region was recorded for this source, so the whole page is shown.
        </p>
      )}
      {error && (
        <p role="alert" className="mx-4 mt-3 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700 dark:bg-red-500/10 dark:text-red-300">
          Could not show the PDF: {error}
        </p>
      )}

      <div ref={frameRef} className="min-h-0 flex-1 overflow-auto bg-zinc-100 p-4 dark:bg-zinc-900">
        <Document
          // The browser caches this URL (the API sends Cache-Control), so switching between
          // sources of the same document doesn't download the file again.
          file={`/api/documents/${source.document_id}/file`}
          onLoadSuccess={(pdf) => {
            setPageCount(pdf.numPages)
            setError(null)
          }}
          onLoadError={(err) => setError(err.message)}
          loading={<p className="text-sm text-zinc-500">Loading PDF…</p>}
        >
          {width > 0 && (
            // `w-fit` + no padding: exactly as big as the rendered canvas, so percentages inside it are
            // page fractions. (`width` from useWidth is already the content width, padding excluded.)
            <div className="relative w-fit bg-white leading-[0] shadow-md">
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
                  data-bbox={source.kind}
                  className={`pointer-events-none absolute box-border rounded-sm border-2 ${
                    BOX[source.kind] ?? BOX.text
                  }`}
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
