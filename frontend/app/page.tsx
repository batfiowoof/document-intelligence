"use client";

import { useCallback, useEffect, useRef } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { FileText, Menu, MessagesSquare, X } from "lucide-react";
import { Sidebar } from "@/app/components/Sidebar";
import { Chat } from "@/app/components/Chat";
import { DocumentViewer } from "@/app/components/DocumentViewer";
import { ResizeHandle } from "@/app/components/ResizeHandle";
import { IconButton } from "@/app/components/ui/IconButton";
import { cn } from "@/app/components/ui/cn";
import {
  useConversationsBootstrap,
  useConversationStore,
} from "@/app/lib/stores/conversationStore";
import { useUIStore } from "@/app/lib/stores/uiStore";

const SIDEBAR_PX = 260;
const HANDLE_PX = 6;

export default function Home() {
  // Conversation state is loaded once here (mount summaries + lazy messages);
  // Chat/Sidebar read it directly from the store.
  useConversationsBootstrap();
  const activeId = useConversationStore((s) => s.activeId);

  const tab = useUIStore((s) => s.tab);
  const setTab = useUIStore((s) => s.setTab);
  const hasSource = useUIStore((s) => s.source !== null);
  const drawerOpen = useUIStore((s) => s.drawerOpen);
  const setDrawerOpen = useUIStore((s) => s.setDrawerOpen);
  const ratio = useUIStore((s) => s.ratio);
  const setRatio = useUIStore((s) => s.setRatio);
  const hydrateRatio = useUIStore((s) => s.hydrateRatio);

  const reduceMotion = useReducedMotion();
  const t = useTranslations("common");
  const tNav = useTranslations("nav");
  const gridRef = useRef<HTMLDivElement>(null);

  // Read the persisted split ratio after mount (avoids a hydration mismatch on
  // the inline CSS vars).
  useEffect(() => {
    hydrateRatio();
  }, [hydrateRatio]);

  const getRegion = useCallback(() => {
    const el = gridRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      left: rect.left + SIDEBAR_PX,
      width: rect.width - SIDEBAR_PX - HANDLE_PX,
    };
  }, []);

  // Close the mobile drawer on Escape.
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) =>
      e.key === "Escape" && setDrawerOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen, setDrawerOpen]);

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
        {/* key forces a remount on conversation switch, resetting input/busy. */}
        <Chat key={activeId} />
      </section>

      {/* Resize handle — desktop only (its own grid track) */}
      <ResizeHandle ratio={ratio} onRatio={setRatio} getRegion={getRegion} />

      {/* Source viewer — column on desktop, tab panel on mobile */}
      <section
        className={cn(
          "min-h-0",
          tab === "source" ? "flex-1" : "hidden",
          "lg:block lg:flex-none",
        )}
      >
        <DocumentViewer />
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
            {id === "source" && hasSource && tab !== "source" && (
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
