"use client";

import { useEffect, useRef, useState } from "react";
import { listDocuments, uploadDocument, type DocumentItem } from "@/app/lib/api";

const STATUS_STYLE: Record<DocumentItem["status"], string> = {
  pending: "text-amber-600",
  processing: "text-amber-600",
  ready: "text-green-600",
  failed: "text-red-600",
};

export function Sidebar() {
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  async function refresh() {
    try {
      setDocs(await listDocuments());
    } catch {
      /* backend not up yet */
    }
  }

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 2500);
    return () => clearInterval(t);
  }, []);

  async function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      await uploadDocument(file);
      await refresh();
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-neutral-200 p-4 dark:border-neutral-800">
        <h1 className="mb-3 text-sm font-semibold">Document Intelligence</h1>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf,.docx,.txt"
          onChange={onFile}
          className="hidden"
        />
        <button
          onClick={() => fileRef.current?.click()}
          disabled={uploading}
          className="w-full rounded-lg border border-dashed border-neutral-400 py-2 text-sm hover:bg-neutral-50 disabled:opacity-50 dark:hover:bg-neutral-900"
        >
          {uploading ? "Uploading…" : "+ Upload document"}
        </button>
      </div>
      <div className="flex-1 overflow-auto p-2">
        {docs.length === 0 && (
          <p className="p-2 text-xs text-neutral-500">No documents yet.</p>
        )}
        {docs.map((d) => (
          <div
            key={d.id}
            className="rounded-lg px-2 py-2 text-sm hover:bg-neutral-50 dark:hover:bg-neutral-900"
          >
            <p className="truncate">{d.filename}</p>
            <p className={`text-xs ${STATUS_STYLE[d.status]}`}>
              {d.status}
              {d.status === "ready" && d.page_count
                ? ` · ${d.page_count}p`
                : ""}
              {d.status === "failed" && d.error ? ` · ${d.error}` : ""}
            </p>
          </div>
        ))}
      </div>
    </div>
  );
}
