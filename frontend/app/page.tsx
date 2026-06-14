"use client";

import { useEffect, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { FileText, Menu, MessagesSquare, X } from "lucide-react";
import { Sidebar } from "@/app/components/Sidebar";
import { Chat } from "@/app/components/Chat";
import { DocumentViewer, type Highlight } from "@/app/components/DocumentViewer";
import { IconButton } from "@/app/components/ui/IconButton";
import { cn } from "@/app/components/ui/cn";
import type { Citation } from "@/app/lib/api";

type Tab = "chat" | "source";

export default function Home() {
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [tab, setTab] = useState<Tab>("chat");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const reduceMotion = useReducedMotion();

  function onCite(c: Citation) {
    setHighlight({
      documentId: c.document_id,
      charStart: c.char_start,
      charEnd: c.char_end,
      page: c.page,
      nonce: Date.now(),
    });
    setTab("source"); // jump to the source on mobile (no-op visually on desktop)
  }

  // Close the mobile drawer on Escape.
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawerOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  return (
    <div className="flex h-dvh flex-col overflow-hidden lg:grid lg:grid-cols-[260px_minmax(0,1fr)_minmax(0,1fr)] lg:grid-rows-1 lg:divide-x lg:divide-border">
      {/* Mobile top bar */}
      <header className="flex items-center gap-2 border-b border-border bg-surface px-3 py-2 lg:hidden">
        <IconButton label="Open documents" onClick={() => setDrawerOpen(true)}>
          <Menu className="h-5 w-5" aria-hidden />
        </IconButton>
        <h1 className="text-sm font-semibold text-foreground">
          Document Intelligence
        </h1>
      </header>

      {/* Sidebar — desktop column */}
      <aside className="hidden min-h-0 lg:block">
        <Sidebar />
      </aside>

      {/* Chat — column on desktop, tab panel on mobile */}
      <section
        className={cn(
          "min-h-0",
          tab === "chat" ? "flex-1" : "hidden",
          "lg:block lg:flex-none",
        )}
      >
        <Chat onCite={onCite} />
      </section>

      {/* Source viewer — column on desktop, tab panel on mobile */}
      <section
        className={cn(
          "min-h-0",
          tab === "source" ? "flex-1" : "hidden",
          "lg:block lg:flex-none",
        )}
      >
        <DocumentViewer highlight={highlight} />
      </section>

      {/* Mobile tab bar */}
      <nav className="flex border-t border-border bg-surface lg:hidden">
        {(
          [
            { id: "chat" as const, label: "Chat", Icon: MessagesSquare },
            { id: "source" as const, label: "Source", Icon: FileText },
          ]
        ).map(({ id, label, Icon }) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            aria-current={tab === id ? "page" : undefined}
            className={cn(
              "flex flex-1 items-center justify-center gap-1.5 py-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent",
              tab === id
                ? "text-accent"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="h-4 w-4" aria-hidden />
            {label}
            {id === "source" && highlight && tab !== "source" && (
              <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden />
            )}
          </button>
        ))}
      </nav>

      {/* Mobile drawer */}
      <AnimatePresence>
        {drawerOpen && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
              onClick={() => setDrawerOpen(false)}
              className="absolute inset-0 bg-black/50"
              aria-hidden
            />
            <motion.aside
              initial={reduceMotion ? { x: 0 } : { x: "-100%" }}
              animate={{ x: 0 }}
              exit={reduceMotion ? { x: 0, opacity: 0 } : { x: "-100%" }}
              transition={{ duration: 0.25, ease: "easeOut" }}
              role="dialog"
              aria-modal="true"
              aria-label="Documents"
              className="absolute inset-y-0 left-0 w-[280px] max-w-[85%] border-r border-border bg-surface shadow-xl"
            >
              <div className="flex h-full flex-col">
                <div className="flex justify-end p-2">
                  <IconButton
                    label="Close documents"
                    onClick={() => setDrawerOpen(false)}
                  >
                    <X className="h-5 w-5" aria-hidden />
                  </IconButton>
                </div>
                <div className="min-h-0 flex-1">
                  <Sidebar />
                </div>
              </div>
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}
