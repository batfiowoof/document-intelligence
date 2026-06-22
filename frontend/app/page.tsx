"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { FileText, Menu, MessagesSquare, X } from "lucide-react";
import { Sidebar } from "@/app/components/Sidebar";
import { Chat } from "@/app/components/Chat";
import { DocumentViewer, type SourceView } from "@/app/components/DocumentViewer";
import { ResizeHandle } from "@/app/components/ResizeHandle";
import { IconButton } from "@/app/components/ui/IconButton";
import { cn } from "@/app/components/ui/cn";
import { useConversations } from "@/app/lib/useConversations";
import { refineHighlight, type Citation } from "@/app/lib/api";

type Tab = "chat" | "source";

const SIDEBAR_PX = 260;
const HANDLE_PX = 6;
const SPLIT_KEY = "chatViewerSplit";
const MIN_RATIO = 0.2;
const MAX_RATIO = 0.8;

export default function Home() {
  const [source, setSource] = useState<SourceView | null>(null);
  const [activeCollectionId, setActiveCollectionId] = useState<string | null>(
    null,
  );
  const [tab, setTab] = useState<Tab>("chat");
  // A suggested question from the doc viewer, handed to Chat to drop into its
  // input (cleared once consumed). Crosses Source → Chat (opposite of onCite).
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [ratio, setRatio] = useState(0.5);
  const reduceMotion = useReducedMotion();
  const t = useTranslations("common");
  const tNav = useTranslations("nav");
  const gridRef = useRef<HTMLDivElement>(null);

  const {
    conversations,
    activeId,
    active,
    setActiveMessages,
    setActiveDocumentIds,
    removeDocumentEverywhere,
    newConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
  } = useConversations();

  // Lightweight summaries (id + title), most-recently-updated first, so the
  // sidebar list doesn't carry full message arrays.
  const summaries = useMemo(
    () =>
      [...conversations]
        .sort((a, b) => b.updatedAt - a.updatedAt)
        .map((c) => ({ id: c.id, title: c.title })),
    [conversations],
  );

  // Load the persisted split ratio after mount (avoids a hydration mismatch on
  // the inline CSS vars).
  useEffect(() => {
    const stored = Number(localStorage.getItem(SPLIT_KEY));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time hydration of persisted split
    if (stored >= MIN_RATIO && stored <= MAX_RATIO) setRatio(stored);
  }, []);

  const onRatio = useCallback((r: number) => {
    setRatio(r);
    try {
      localStorage.setItem(SPLIT_KEY, String(r));
    } catch {
      /* persistence is best-effort */
    }
  }, []);

  const getRegion = useCallback(() => {
    const el = gridRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      left: rect.left + SIDEBAR_PX,
      width: rect.width - SIDEBAR_PX - HANDLE_PX,
    };
  }, []);

  // Each citation click gets an id; a refine result only applies if its click is
  // still the latest, so a slow refine can't clobber a newer click.
  const citeReqRef = useRef(0);

  async function onCite(c: Citation, answerSentence?: string) {
    const reqId = ++citeReqRef.current;
    // 1. Instant coarse highlight from the citation's own range.
    setSource({
      documentId: c.document_id,
      highlight: {
        charStart: c.char_start,
        charEnd: c.char_end,
        page: c.page,
        bbox: c.bbox,
        nonce: Date.now(),
      },
    });
    setTab("source"); // jump to the source on mobile (no-op visually on desktop)

    // 2. Refine against the answer sentence at the [n] marker, then tighten.
    if (!answerSentence) return;
    try {
      const r = await refineHighlight(c.chunk_id, answerSentence);
      if (citeReqRef.current !== reqId) return; // superseded by a newer click
      if (!r.narrowed) return; // no-op narrow returns the whole chunk — keep coarse
      setSource({
        documentId: c.document_id,
        highlight: {
          charStart: r.char_start,
          charEnd: r.char_end,
          page: r.page,
          bbox: r.bbox,
          nonce: Date.now(), // re-scroll + re-pulse to the tighter range
        },
      });
    } catch {
      /* keep the coarse highlight — refine is best-effort */
    }
  }

  function openDocument(id: string) {
    setSource({ documentId: id, highlight: null });
    setTab("source");
    setDrawerOpen(false);
  }

  // Close the mobile drawer on Escape.
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawerOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const sidebarProps = {
    conversations: summaries,
    activeConversationId: activeId,
    onNewConversation: newConversation,
    onSelectConversation: selectConversation,
    onRenameConversation: renameConversation,
    onDeleteConversation: deleteConversation,
    onOpenDocument: openDocument,
    onDocumentDeleted: (id: string) => {
      setSource((s) => (s?.documentId === id ? null : s));
      removeDocumentEverywhere(id); // prune from every chat's scope
    },
    activeDocumentId: source?.documentId,
    activeCollectionId,
    onSelectCollection: setActiveCollectionId,
  };

  return (
    <div
      ref={gridRef}
      style={
        {
          "--chat-fr": `${ratio}fr`,
          "--view-fr": `${1 - ratio}fr`,
        } as React.CSSProperties
      }
      className="flex h-dvh flex-col overflow-hidden lg:grid lg:grid-rows-1 lg:[grid-template-columns:260px_minmax(0,var(--chat-fr))_6px_minmax(0,var(--view-fr))]"
    >
      {/* Mobile top bar */}
      <header className="flex items-center gap-2 border-b border-border bg-surface px-3 py-2 lg:hidden">
        <IconButton label={tNav("openDocuments")} onClick={() => setDrawerOpen(true)}>
          <Menu className="h-5 w-5" aria-hidden />
        </IconButton>
        <h1 className="text-sm font-semibold text-foreground">
          {t("appName")}
        </h1>
      </header>

      {/* Sidebar — desktop column */}
      <aside className="hidden min-h-0 border-r border-border lg:block">
        <Sidebar {...sidebarProps} />
      </aside>

      {/* Chat — column on desktop, tab panel on mobile */}
      <section
        className={cn(
          "min-h-0",
          tab === "chat" ? "flex-1" : "hidden",
          "lg:block lg:flex-none",
        )}
      >
        <Chat
          key={activeId}
          conversationId={activeId}
          messages={active?.messages ?? []}
          setMessages={setActiveMessages}
          onCite={onCite}
          documentIds={active?.documentIds}
          onChangeDocumentIds={setActiveDocumentIds}
          pendingQuestion={pendingQuestion}
          onPendingConsumed={() => setPendingQuestion(null)}
        />
      </section>

      {/* Resize handle — desktop only (its own grid track) */}
      <ResizeHandle ratio={ratio} onRatio={onRatio} getRegion={getRegion} />

      {/* Source viewer — column on desktop, tab panel on mobile */}
      <section
        className={cn(
          "min-h-0",
          tab === "source" ? "flex-1" : "hidden",
          "lg:block lg:flex-none",
        )}
      >
        <DocumentViewer
          view={source}
          onClose={() => {
            setSource(null);
            setTab("chat");
          }}
          onAskQuestion={(q) => {
            setPendingQuestion(q);
            setTab("chat");
          }}
        />
      </section>

      {/* Mobile tab bar */}
      <nav className="flex border-t border-border bg-surface lg:hidden">
        {(
          [
            { id: "chat" as const, label: tNav("chatTab"), Icon: MessagesSquare },
            { id: "source" as const, label: tNav("sourceTab"), Icon: FileText },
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
            {id === "source" && source && tab !== "source" && (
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
              aria-label={tNav("documents")}
              className="absolute inset-y-0 left-0 w-[280px] max-w-[85%] border-r border-border bg-surface shadow-xl"
            >
              <div className="flex h-full flex-col">
                <div className="flex justify-end p-2">
                  <IconButton
                    label={tNav("closeDocuments")}
                    onClick={() => setDrawerOpen(false)}
                  >
                    <X className="h-5 w-5" aria-hidden />
                  </IconButton>
                </div>
                <div className="min-h-0 flex-1">
                  <Sidebar {...sidebarProps} />
                </div>
              </div>
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}
