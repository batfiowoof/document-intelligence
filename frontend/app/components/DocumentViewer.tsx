"use client";

import { useEffect, useRef, useState } from "react";
import { getDocument, type DocumentDetail } from "@/app/lib/api";

export interface Highlight {
  documentId: string;
  charStart: number;
  charEnd: number;
  // bumped each click so repeated clicks on the same citation re-scroll
  nonce: number;
}

export function DocumentViewer({ highlight }: { highlight: Highlight | null }) {
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const markRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!highlight) return;
    if (doc?.id === highlight.documentId) return;
    setLoading(true);
    getDocument(highlight.documentId)
      .then(setDoc)
      .finally(() => setLoading(false));
  }, [highlight, doc?.id]);

  useEffect(() => {
    if (markRef.current) {
      markRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [highlight, doc]);

  if (!highlight) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-center text-sm text-neutral-500">
        Click a citation marker in an answer to view the source passage here.
      </div>
    );
  }

  if (loading || !doc) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-neutral-500">
        Loading document…
      </div>
    );
  }

  const text = doc.extracted_text ?? "";
  const start = Math.max(0, Math.min(highlight.charStart, text.length));
  const end = Math.max(start, Math.min(highlight.charEnd, text.length));

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-neutral-200 px-4 py-3 dark:border-neutral-800">
        <p className="truncate text-sm font-medium">{doc.filename}</p>
        <p className="text-xs text-neutral-500">
          {doc.page_count ?? "?"} pages
        </p>
      </div>
      <pre className="flex-1 overflow-auto whitespace-pre-wrap px-4 py-4 font-mono text-[13px] leading-relaxed">
        {text.slice(0, start)}
        <span
          ref={markRef}
          className="rounded bg-yellow-200 px-0.5 text-black dark:bg-yellow-400/80"
        >
          {text.slice(start, end)}
        </span>
        {text.slice(end)}
      </pre>
    </div>
  );
}
