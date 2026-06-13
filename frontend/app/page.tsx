"use client";

import { useState } from "react";
import { Sidebar } from "@/app/components/Sidebar";
import { Chat } from "@/app/components/Chat";
import { DocumentViewer, type Highlight } from "@/app/components/DocumentViewer";
import type { Citation } from "@/app/lib/api";

export default function Home() {
  const [highlight, setHighlight] = useState<Highlight | null>(null);

  function onCite(c: Citation) {
    setHighlight({
      documentId: c.document_id,
      charStart: c.char_start,
      charEnd: c.char_end,
      nonce: Date.now(),
    });
  }

  return (
    <main className="grid h-screen grid-cols-[260px_minmax(0,1fr)_minmax(0,1fr)] divide-x divide-neutral-200 dark:divide-neutral-800">
      <aside className="min-h-0">
        <Sidebar />
      </aside>
      <section className="min-h-0">
        <Chat onCite={onCite} />
      </section>
      <section className="min-h-0">
        <DocumentViewer highlight={highlight} />
      </section>
    </main>
  );
}
