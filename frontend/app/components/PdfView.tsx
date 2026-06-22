"use client";

// Rendered-PDF viewer with citation highlight overlays. Loaded only on the
// client (via next/dynamic ssr:false in DocumentViewer) because react-pdf / pdf.js
// rely on browser APIs. The plain-text highlight path lives in DocumentViewer for
// non-PDFs and legacy chunks without bbox geometry.

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { Skeleton } from "@/app/components/ui/Skeleton";
import type { BBoxRect } from "@/app/lib/api";

// Recommended worker setup for bundlers (react-pdf v10 README). new URL(...,
// import.meta.url) is understood by Turbopack, so the worker is emitted as an asset.
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

export interface PdfHighlight {
  page: number;
  bbox: BBoxRect[] | null;
  nonce: number;
}

interface PdfViewProps {
  fileUrl: string;
  /** Per-page [width, height] in PDF points; keyed by page number string. */
  pageDims: Record<string, [number, number]> | null;
  highlight: PdfHighlight | null;
}

export function PdfView({ fileUrl, pageDims, highlight }: PdfViewProps) {
  const [numPages, setNumPages] = useState(0);
  const [width, setWidth] = useState(0);
  const containerRef = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  // The first highlight rect on the cited page — the precise scroll anchor.
  const highlightRef = useRef<HTMLDivElement>(null);
  const reduceMotion = useReducedMotion();

  // Track the container width so pages render at the available width (and the
  // point->pixel scale below stays in sync with the rendered size).
  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => setWidth(el.clientWidth);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Scroll the cited highlight into view and let it pulse when a citation is
  // clicked. Prefer the exact rect (so it works within a tall or single page,
  // where scrolling only to the page top leaves the passage off-screen); fall
  // back to the page top when the chunk has no bbox geometry. `width` is a dep
  // because the rects/pages only mount once the container width is measured.
  useEffect(() => {
    if (!highlight) return;
    if (highlightRef.current) {
      highlightRef.current.scrollIntoView({
        behavior: reduceMotion ? "auto" : "smooth",
        block: "center",
      });
    } else {
      pageRefs.current.get(highlight.page)?.scrollIntoView({
        behavior: reduceMotion ? "auto" : "smooth",
        block: "start",
      });
    }
  }, [highlight, numPages, width, reduceMotion]);

  return (
    <div ref={containerRef} className="flex-1 overflow-auto bg-surface-muted">
      <Document
        file={fileUrl}
        onLoadSuccess={({ numPages }) => setNumPages(numPages)}
        loading={
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-3 w-full" />
            ))}
          </div>
        }
        error={
          <p className="p-4 text-sm text-danger">Couldn&apos;t render the PDF.</p>
        }
      >
        {width > 0 &&
          Array.from({ length: numPages }, (_, i) => {
            const pageNumber = i + 1;
            const dims = pageDims?.[String(pageNumber)];
            const scale = dims ? width / dims[0] : 1;
            // highlight.bbox is already scoped to this citation; render its rects
            // on whichever page each one belongs to (a chunk can straddle a page
            // break). The scroll target stays the chunk's start page.
            const rects = (highlight?.bbox ?? []).filter(
              (b) => b.page === pageNumber,
            );
            return (
              <div
                key={pageNumber}
                ref={(el) => {
                  if (el) pageRefs.current.set(pageNumber, el);
                  else pageRefs.current.delete(pageNumber);
                }}
                className="relative mx-auto my-4 w-fit shadow-sm"
              >
                <Page pageNumber={pageNumber} width={width} />
                {/* Overlay highlight rects. PyMuPDF gives top-left-origin points
                    and pdf.js's default viewport bakes in the bottom-left→top-left
                    flip, so the two agree and a plain point*scale works. (If a box
                    ever renders vertically mirrored, the fix is
                    top = (dims[1] - y1) * scale.) Assumes no page /Rotate. */}
                {rects.map((b, idx) => (
                  <div
                    key={`${highlight?.nonce}-${idx}`}
                    // Anchor the scroll to the first rect on the cited start page.
                    ref={
                      idx === 0 && pageNumber === highlight?.page
                        ? highlightRef
                        : undefined
                    }
                    aria-hidden
                    className={
                      "pointer-events-none absolute rounded-sm bg-highlight/40 ring-1 ring-highlight" +
                      (reduceMotion ? "" : " animate-highlight-pulse")
                    }
                    style={{
                      left: b.rect[0] * scale,
                      top: b.rect[1] * scale,
                      width: (b.rect[2] - b.rect[0]) * scale,
                      height: (b.rect[3] - b.rect[1]) * scale,
                    }}
                  />
                ))}
              </div>
            );
          })}
      </Document>
    </div>
  );
}

export default PdfView;
