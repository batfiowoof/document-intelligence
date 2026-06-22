"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import dynamic from "next/dynamic";
import { AlertTriangle, ChevronDown, FileText, Sparkles, X } from "lucide-react";
import {
  getDocument,
  getDocumentFileUrl,
  type BBoxRect,
  type DocumentDetail,
} from "@/app/lib/api";
import { Button } from "@/app/components/ui/Button";
import { IconButton } from "@/app/components/ui/IconButton";
import { Skeleton } from "@/app/components/ui/Skeleton";
import { cn } from "@/app/components/ui/cn";

// react-pdf/pdf.js are browser-only — load the viewer on the client only.
const PdfView = dynamic(
  () => import("@/app/components/PdfView").then((m) => m.PdfView),
  { ssr: false },
);

export interface Highlight {
  charStart: number;
  charEnd: number;
  page: number;
  // Highlight rects over the rendered PDF (PDFs only); null falls back to text.
  bbox: BBoxRect[] | null;
  // bumped each click so repeated clicks on the same citation re-scroll + re-pulse
  nonce: number;
}

function isPdfDoc(doc: DocumentDetail): boolean {
  return (
    doc.mime === "application/pdf" || doc.filename.toLowerCase().endsWith(".pdf")
  );
}

export interface SourceView {
  documentId: string;
  /** Present when opened from a citation; null when browsing the whole doc. */
  highlight: Highlight | null;
}

function CenterMessage({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
      {children}
    </div>
  );
}

/** Collapsible panel under the viewer header showing the post-ingest summary and
 *  starter-question chips. A chip click hands the question up to the chat. */
function SummaryPanel({
  summary,
  questions,
  defaultOpen,
  onAsk,
}: {
  summary: string;
  questions: string[];
  defaultOpen: boolean;
  onAsk?: (q: string) => void;
}) {
  const t = useTranslations("viewer");
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border-b border-border bg-surface-muted/40">
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
      >
        <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden />
        <span className="flex-1">{t("summaryTitle")}</span>
        <ChevronDown
          className={cn("h-4 w-4 transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </button>
      {open && (
        <div className="space-y-3 px-4 pb-3">
          <p className="text-sm leading-relaxed text-muted-foreground">
            {summary}
          </p>
          {questions.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {questions.map((q, i) => (
                <button
                  key={i}
                  onClick={() => onAsk?.(q)}
                  className="rounded-full border border-border bg-surface px-3 py-1 text-left text-xs text-foreground transition-colors hover:border-accent hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                >
                  {q}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function DocumentViewer({
  view,
  onClose,
  onAskQuestion,
}: {
  view: SourceView | null;
  onClose?: () => void;
  /** Called when a suggested-question chip is clicked — the parent drops it into
   *  the chat input and switches to the Chat tab. */
  onAskQuestion?: (q: string) => void;
}) {
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [fileUrl, setFileUrl] = useState<string | null>(null);
  const markRef = useRef<HTMLSpanElement>(null);
  const t = useTranslations("viewer");

  const highlight = view?.highlight ?? null;

  const load = useCallback((id: string) => {
    setLoading(true);
    setError(false);
    getDocument(id)
      .then(setDoc)
      .catch(() => setError(true))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!view) return;
    if (doc?.id === view.documentId) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch source doc when selection changes
    load(view.documentId);
  }, [view, doc?.id, load]);

  useEffect(() => {
    if (!highlight) return;
    markRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [highlight, doc]);

  // For PDFs, fetch the original bytes as an object URL for react-pdf. The cleanup
  // revokes the URL and clears state when the document changes or the viewer
  // unmounts — which also resets fileUrl when switching to a non-PDF doc.
  useEffect(() => {
    if (!doc || !isPdfDoc(doc)) return;
    let url: string | null = null;
    let cancelled = false;
    getDocumentFileUrl(doc.id)
      .then((u) => {
        url = u;
        if (cancelled) URL.revokeObjectURL(u);
        else setFileUrl(u);
      })
      .catch(() => {
        if (!cancelled) setError(true);
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
      setFileUrl(null);
    };
  }, [doc]);

  if (!view) {
    return (
      <CenterMessage>
        <FileText className="h-7 w-7 text-muted-foreground" aria-hidden />
        <p className="text-sm font-medium text-foreground">
          {t("noSourceTitle")}
        </p>
        <p className="max-w-xs text-xs text-muted-foreground">
          {t("noSourceBody")}
        </p>
      </CenterMessage>
    );
  }

  if (error) {
    return (
      <CenterMessage>
        <AlertTriangle className="h-7 w-7 text-danger" aria-hidden />
        <p className="text-sm font-medium text-foreground">
          {t("loadErrorTitle")}
        </p>
        <p className="max-w-xs text-xs text-muted-foreground">
          {t("loadErrorBody")}
        </p>
        <Button
          size="sm"
          variant="secondary"
          className="mt-1"
          onClick={() => load(view.documentId)}
        >
          {t("tryAgain")}
        </Button>
      </CenterMessage>
    );
  }

  if (loading || !doc) {
    return (
      <div className="flex h-full flex-col bg-surface">
        <div className="border-b border-border px-4 py-3">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="mt-2 h-3 w-20" />
        </div>
        <div className="flex-1 space-y-2 p-4">
          {Array.from({ length: 10 }).map((_, i) => (
            <Skeleton key={i} className="h-3 w-full" />
          ))}
        </div>
      </div>
    );
  }

  const pdf = isPdfDoc(doc);
  const text = doc.extracted_text ?? "";
  const start = highlight
    ? Math.max(0, Math.min(highlight.charStart, text.length))
    : 0;
  const end = highlight
    ? Math.max(start, Math.min(highlight.charEnd, text.length))
    : 0;

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-foreground">
            {doc.filename}
          </p>
          <p className="text-xs text-muted-foreground">
            {doc.page_count
              ? t("pages", { count: doc.page_count })
              : t("document")}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {highlight ? (
            <span className="rounded-md bg-citation px-2 py-1 text-xs font-medium text-citation-foreground">
              {t("citedPage", { page: highlight.page })}
            </span>
          ) : (
            <span className="rounded-md bg-surface-muted px-2 py-1 text-xs font-medium text-muted-foreground">
              {t("source")}
            </span>
          )}
          {onClose && (
            <IconButton
              label={t("closeSource")}
              onClick={onClose}
              className="h-8 w-8"
            >
              <X className="h-4 w-4" aria-hidden />
            </IconButton>
          )}
        </div>
      </div>
      {doc.summary && (
        // Re-key on highlight presence so the panel collapses when a citation is
        // being read and expands when browsing the whole doc.
        <SummaryPanel
          key={`${doc.id}-${highlight ? 1 : 0}`}
          summary={doc.summary}
          questions={doc.suggested_questions ?? []}
          defaultOpen={!highlight}
          onAsk={onAskQuestion}
        />
      )}
      {pdf ? (
        fileUrl ? (
          <PdfView
            fileUrl={fileUrl}
            pageDims={doc.page_dims}
            highlight={
              highlight
                ? {
                    page: highlight.page,
                    bbox: highlight.bbox,
                    nonce: highlight.nonce,
                  }
                : null
            }
          />
        ) : (
          <div className="flex-1 space-y-2 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-3 w-full" />
            ))}
          </div>
        )
      ) : text ? (
        <pre className="flex-1 overflow-auto whitespace-pre-wrap px-4 py-4 font-mono text-[13px] leading-relaxed text-foreground">
          {highlight ? (
            <>
              {text.slice(0, start)}
              <span
                key={highlight.nonce}
                ref={markRef}
                className="rounded bg-highlight px-0.5 text-highlight-foreground animate-highlight-pulse"
              >
                {text.slice(start, end)}
              </span>
              {text.slice(end)}
            </>
          ) : (
            text
          )}
        </pre>
      ) : (
        <CenterMessage>
          <p className="text-sm text-muted-foreground">{t("noText")}</p>
        </CenterMessage>
      )}
    </div>
  );
}
