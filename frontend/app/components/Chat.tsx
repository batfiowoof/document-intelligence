"use client";

import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Check,
  ChevronDown,
  Copy,
  Download,
  Files,
  MessagesSquare,
  Minus,
  Printer,
  RotateCw,
  Send,
  Share,
  Share2,
  Square,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import {
  listCollections,
  listDocuments,
  setMessageFeedback,
  streamQuery,
  type Citation,
  type Collection,
  type DocumentItem,
  type HistoryTurn,
} from "@/app/lib/api";
import {
  useActiveConversation,
  useConversationStore,
  type Message,
} from "@/app/lib/stores/conversationStore";
import { useUIStore } from "@/app/lib/stores/uiStore";
import { planCitations } from "@/app/lib/citations";
import { tokenizeInline } from "@/app/lib/inlineMarkdown";
import {
  buildMarkdown,
  canShare,
  copyMarkdown,
  downloadMarkdown,
  exportFilename,
  shareAnswer,
  type ExportPayload,
} from "@/app/lib/exportAnswer";
import { PrintAnswer } from "@/app/components/PrintAnswer";
import { Button } from "@/app/components/ui/Button";
import { IconButton } from "@/app/components/ui/IconButton";
import { cn } from "@/app/components/ui/cn";
import { useToast } from "@/app/components/ui/Toast";

function AnswerText({
  text,
  citations,
  onCite,
}: {
  text: string;
  citations: Citation[];
  onCite: (c: Citation, answerSentence?: string) => void;
}) {
  const t = useTranslations("chat");
  // Resolve which `[n]` markers render and as what number (re-routing, relevance
  // gate, academic numbering, duplicate collapse) — see app/lib/citations.ts.
  const { parts, rendered } = planCitations(text, citations);

  return (
    <>
      {parts.map((part, i) => {
        if (i % 2 === 1) {
          const info = rendered.get(i);
          if (!info) return null;
          const { citation, display, claim } = info;
          // The chapter breadcrumb, when the source document has a section tree.
          // Shown on hover and to screen readers — it answers "which policy is
          // this?", which a filename and page number alone can't.
          const crumb = citation.section_path ?? null;
          return (
            <button
              key={i}
              onClick={() => onCite(citation, claim)}
              title={crumb ?? undefined}
              aria-label={
                crumb
                  ? t("citationAriaSection", {
                      marker: display,
                      filename: citation.filename,
                      page: citation.page,
                      section: crumb,
                    })
                  : t("citationAria", {
                      marker: display,
                      filename: citation.filename,
                      page: citation.page,
                    })
              }
              className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-citation px-1.5 align-[0.05em] text-xs font-semibold text-citation-foreground transition-colors hover:brightness-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {display}
            </button>
          );
        }
        // Plain text between markers: render light inline markdown (the model
        // emits **bold** / *italic* / `code`). Citation splitting already ran, so
        // this never sees a `[n]` marker.
        return <Fragment key={i}>{renderInline(part, i)}</Fragment>;
      })}
    </>
  );
}

/**
 * Compact source list under a finished answer: which document and — when the
 * document has a chapter tree — which section each citation came from.
 *
 * This is what makes a multi-department answer legible: "Expenses › Travel" from
 * the Finance handbook reads very differently from the same sentence in HR's.
 * Reuses `planCitations` so the numbers here always match the inline chips
 * (including re-routing and the relevance gate); deduped by display number.
 */
function AnswerSources({
  text,
  citations,
  onCite,
}: {
  text: string;
  citations: Citation[];
  onCite: (c: Citation, answerSentence?: string) => void;
}) {
  const t = useTranslations("chat");
  const { rendered } = planCitations(text, citations);

  const seen = new Set<number>();
  const rows: { display: number; citation: Citation; claim: string }[] = [];
  for (const info of rendered.values()) {
    if (seen.has(info.display)) continue;
    seen.add(info.display);
    rows.push(info);
  }
  if (rows.length === 0) return null;
  rows.sort((a, b) => a.display - b.display);

  return (
    <div className="mt-2 border-t border-border pt-2">
      <p className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {t("sourcesTitle")}
      </p>
      <ul className="space-y-0.5">
        {rows.map(({ display, citation, claim }) => (
          <li key={display}>
            <button
              type="button"
              onClick={() => onCite(citation, claim)}
              className="flex w-full items-baseline gap-1.5 rounded px-1 py-0.5 text-left text-xs text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              <span className="shrink-0 font-semibold text-citation-foreground">
                [{display}]
              </span>
              <span className="min-w-0 flex-1">
                {/* Breadcrumb when the document has sections, filename otherwise —
                    the path already begins with the filename, so never both. */}
                <span className="break-words">
                  {citation.section_path ?? citation.filename}
                </span>
                <span className="ml-1 whitespace-nowrap opacity-70">
                  · {t("sourcePage", { page: citation.page })}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Render a text run's inline markdown (bold/italic/code) as React nodes. */
function renderInline(text: string, keyBase: number) {
  return tokenizeInline(text).map((tok, j) => {
    const key = `${keyBase}-${j}`;
    if (tok.type === "bold")
      return (
        <strong key={key} className="font-semibold">
          {tok.value}
        </strong>
      );
    if (tok.type === "italic") return <em key={key}>{tok.value}</em>;
    if (tok.type === "code")
      return (
        <code
          key={key}
          className="rounded bg-surface-muted px-1 py-0.5 font-mono text-[0.85em]"
        >
          {tok.value}
        </code>
      );
    return <Fragment key={key}>{tok.value}</Fragment>;
  });
}

/** 👍/👎 controls under a completed assistant answer. `value` is the current vote
 *  (1 up / -1 down / null none); clicking the active thumb again un-votes. */
function FeedbackButtons({
  value,
  onVote,
}: {
  value: -1 | 1 | null | undefined;
  onVote: (choice: "up" | "down") => void;
}) {
  const t = useTranslations("chat");
  return (
    <div className="flex items-center gap-0.5">
      <IconButton
        label={t("feedbackGood")}
        aria-pressed={value === 1}
        onClick={() => onVote("up")}
        className="h-7 w-7"
      >
        <ThumbsUp
          className={cn(
            "h-3.5 w-3.5",
            value === 1 ? "text-accent fill-current" : "text-muted-foreground",
          )}
          aria-hidden
        />
      </IconButton>
      <IconButton
        label={t("feedbackBad")}
        aria-pressed={value === -1}
        onClick={() => onVote("down")}
        className="h-7 w-7"
      >
        <ThumbsDown
          className={cn(
            "h-3.5 w-3.5",
            value === -1 ? "text-danger fill-current" : "text-muted-foreground",
          )}
          aria-hidden
        />
      </IconButton>
    </div>
  );
}

/**
 * Export menu under a completed answer: copy/download Markdown, print-to-PDF, or
 * Web Share. Mirrors the ScopePicker popover (outside-click + Escape + motion).
 * `onPrint` hands the payload up so Chat can mount <PrintAnswer> and call
 * window.print(); the Markdown actions reuse `buildMarkdown` (which runs
 * planCitations, so exported numbering matches the on-screen chips).
 */
function ExportMenu({
  question,
  answer,
  citations,
  onPrint,
}: {
  question: string;
  answer: string;
  citations: Citation[];
  onPrint: (payload: ExportPayload) => void;
}) {
  const t = useTranslations("chat");
  const reduceMotion = useReducedMotion();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const payload: ExportPayload = { question, answer, citations };

  async function onCopy() {
    setOpen(false);
    try {
      await copyMarkdown(buildMarkdown(payload));
      toast({ message: t("exportCopied"), variant: "success" });
    } catch {
      toast({ message: t("exportCopyError"), variant: "error" });
    }
  }

  function onDownload() {
    setOpen(false);
    try {
      downloadMarkdown(exportFilename(question), buildMarkdown(payload));
    } catch {
      toast({ message: t("exportError"), variant: "error" });
    }
  }

  function onPrintClick() {
    setOpen(false);
    onPrint(payload);
  }

  async function onShare() {
    setOpen(false);
    try {
      await shareAnswer(question || t("exportMenuTitle"), buildMarkdown(payload));
    } catch (e) {
      // A user-cancelled share rejects with AbortError — not an error to surface.
      if ((e as DOMException)?.name !== "AbortError")
        toast({ message: t("exportError"), variant: "error" });
    }
  }

  const items = [
    { key: "copy", icon: Copy, label: t("exportCopy"), onClick: onCopy },
    { key: "download", icon: Download, label: t("exportDownload"), onClick: onDownload },
    { key: "print", icon: Printer, label: t("exportPrint"), onClick: onPrintClick },
    ...(canShare()
      ? [{ key: "share", icon: Share2, label: t("exportShare"), onClick: onShare }]
      : []),
  ];

  return (
    <div ref={wrapRef} className="relative">
      <IconButton
        label={t("exportAria")}
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="h-7 w-7"
      >
        <Share className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
      </IconButton>

      <AnimatePresence>
        {open && (
          <motion.div
            role="menu"
            aria-label={t("exportMenuTitle")}
            initial={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -4, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -4, scale: 0.98 }}
            transition={{ duration: 0.15, ease: "easeOut" }}
            className="absolute left-0 top-full z-50 mt-1 w-48 overflow-hidden rounded-xl border border-border bg-surface py-1 shadow-xl"
          >
            {items.map(({ key, icon: Icon, label, onClick }) => (
              <button
                key={key}
                type="button"
                role="menuitem"
                onClick={onClick}
                className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-sm text-foreground hover:bg-surface-muted focus-visible:bg-surface-muted focus-visible:outline-none"
              >
                <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                <span className="truncate">{label}</span>
              </button>
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/**
 * Header control that scopes the active chat to a set of documents. `documentIds`
 * is the chat's stored scope: `undefined` = legacy "all documents", `[]` = a new
 * chat that hasn't picked yet, otherwise the attached ids. Toggling a checkbox
 * replaces the scope via `onChange`. Ready documents are fetched on open.
 */
function ScopePicker({
  documentIds,
  onChange,
}: {
  documentIds: string[] | undefined;
  onChange: (ids: string[]) => void;
}) {
  const t = useTranslations("chat");
  const reduceMotion = useReducedMotion();
  const [open, setOpen] = useState(false);
  const [docs, setDocs] = useState<DocumentItem[] | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [error, setError] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  // Fetch the org's ready documents + collections whenever the popover opens.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- clear stale error before refetch on open
    setError(false);
    Promise.all([listDocuments(), listCollections()])
      .then(([allDocs, cols]) => {
        if (cancelled) return;
        setDocs(allDocs.filter((d) => d.status === "ready"));
        setCollections(cols);
      })
      .catch(() => !cancelled && setError(true));
    return () => {
      cancelled = true;
    };
  }, [open]);

  // Close on outside click or Escape.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const selected = new Set(documentIds ?? []);
  const label =
    documentIds === undefined
      ? t("scopeAllDocuments")
      : documentIds.length === 0
        ? t("scopeSelect")
        : t("scopeCount", { count: documentIds.length });

  function toggle(id: string) {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange([...next]);
  }

  // Bucket ready docs under their collection (in collection order), with an
  // "Ungrouped" group last for docs that have no collection. Empty collections
  // are omitted — there's nothing to attach.
  const groups = useMemo(() => {
    if (!docs) return [];
    const byCol = new Map<string | null, DocumentItem[]>();
    for (const d of docs) {
      const list = byCol.get(d.collection_id);
      if (list) list.push(d);
      else byCol.set(d.collection_id, [d]);
    }
    const result: { id: string | null; name: string; docs: DocumentItem[] }[] = [];
    for (const c of collections) {
      const ds = byCol.get(c.id);
      if (ds?.length) result.push({ id: c.id, name: c.name, docs: ds });
    }
    const ungrouped = byCol.get(null);
    if (ungrouped?.length)
      result.push({ id: null, name: t("scopeUngrouped"), docs: ungrouped });
    return result;
  }, [docs, collections, t]);

  // Add every doc in a group if not all are selected; otherwise remove them all.
  function toggleGroup(groupDocs: DocumentItem[]) {
    const ids = groupDocs.map((d) => d.id);
    const allSelected = ids.every((id) => selected.has(id));
    const next = new Set(selected);
    for (const id of ids) {
      if (allSelected) next.delete(id);
      else next.add(id);
    }
    onChange([...next]);
  }

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={t("scopeButtonAria")}
        className={cn(
          "inline-flex max-w-full items-center gap-1.5 rounded-md border border-border bg-background px-2 py-1 text-xs font-medium transition-colors",
          "hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
          documentIds?.length === 0 ? "text-accent" : "text-foreground",
        )}
      >
        <Files className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="truncate">{label}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            role="dialog"
            aria-label={t("scopePopoverTitle")}
            initial={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -4, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -4, scale: 0.98 }}
            transition={{ duration: 0.15, ease: "easeOut" }}
            className="absolute left-0 top-full z-50 mt-1 w-72 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-surface shadow-xl"
          >
            <div className="border-b border-border px-3 py-2">
              <p className="text-xs font-semibold text-foreground">
                {t("scopePopoverTitle")}
              </p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {t("scopePopoverHint")}
              </p>
            </div>
            <div className="max-h-64 overflow-auto py-1">
              {error ? (
                <p className="px-3 py-3 text-xs text-danger">{t("scopeLoadError")}</p>
              ) : docs === null ? (
                <p className="px-3 py-3 text-xs text-muted-foreground">
                  {t("scopeLoading")}
                </p>
              ) : docs.length === 0 ? (
                <p className="px-3 py-3 text-xs text-muted-foreground">
                  {t("scopeEmpty")}
                </p>
              ) : (
                groups.map((g) => {
                  const ids = g.docs.map((d) => d.id);
                  const selCount = ids.filter((id) => selected.has(id)).length;
                  const groupState =
                    selCount === 0
                      ? "none"
                      : selCount === ids.length
                        ? "all"
                        : "some";
                  return (
                    <Fragment key={g.id ?? "__ungrouped__"}>
                      <button
                        type="button"
                        role="menuitemcheckbox"
                        aria-checked={
                          groupState === "all"
                            ? true
                            : groupState === "some"
                              ? "mixed"
                              : false
                        }
                        aria-label={t("scopeCollectionToggleAria", { name: g.name })}
                        onClick={() => toggleGroup(g.docs)}
                        className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:bg-surface-muted"
                      >
                        <span
                          className={cn(
                            "flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                            groupState === "none"
                              ? "border-border bg-background"
                              : "border-accent bg-accent text-accent-foreground",
                          )}
                          aria-hidden
                        >
                          {groupState === "all" && (
                            <Check className="h-3 w-3" strokeWidth={3} />
                          )}
                          {groupState === "some" && (
                            <Minus className="h-3 w-3" strokeWidth={3} />
                          )}
                        </span>
                        <span className="truncate">{g.name}</span>
                      </button>
                      {g.docs.map((d) => {
                        const checked = selected.has(d.id);
                        return (
                          <button
                            key={d.id}
                            type="button"
                            role="menuitemcheckbox"
                            aria-checked={checked}
                            onClick={() => toggle(d.id)}
                            className="flex w-full items-center gap-2.5 py-1.5 pl-8 pr-3 text-left text-sm text-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:bg-surface-muted"
                          >
                            <span
                              className={cn(
                                "flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                                checked
                                  ? "border-accent bg-accent text-accent-foreground"
                                  : "border-border bg-background",
                              )}
                              aria-hidden
                            >
                              {checked && <Check className="h-3 w-3" strokeWidth={3} />}
                            </span>
                            <span className="truncate">{d.filename}</span>
                          </button>
                        );
                      })}
                    </Fragment>
                  );
                })
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/** Client-side cap on how many prior turns to send (the backend re-bounds by a
 * num_ctx-derived char budget). Drops empty placeholders and errored turns so the
 * backend's condense + answer calls never see malformed input. */
const MAX_HISTORY_MESSAGES = 12;
function buildHistory(messages: Message[]): HistoryTurn[] {
  return messages
    .filter((m) => m.content.trim() && !m.error)
    .slice(-MAX_HISTORY_MESSAGES)
    .map((m) => ({ role: m.role, content: m.content }));
}

export function Chat() {
  // All conversation/UI state comes from the stores; the parent keys this
  // component by activeId so a conversation switch remounts it (resetting the
  // input, busy flag, and streaming refs below).
  const active = useActiveConversation();
  const conversationId = useConversationStore((s) => s.activeId);
  const setMessages = useConversationStore((s) => s.setActiveMessages);
  const onChangeDocumentIds = useConversationStore((s) => s.setActiveDocumentIds);
  const onCite = useUIStore((s) => s.cite);
  // A starter question from the doc viewer dropped into the input (then cleared).
  // Populates rather than auto-sends so the scope gate is respected.
  const pendingQuestion = useUIStore((s) => s.pendingQuestion);
  const onPendingConsumed = useUIStore((s) => s.consumePendingQuestion);

  const messages = useMemo(() => active?.messages ?? [], [active]);
  const documentIds = active?.documentIds;

  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  // The answer currently being printed: set it, let <PrintAnswer> paint, then
  // open the browser print dialog (Save as PDF). Cleared once printing returns.
  const [printPayload, setPrintPayload] = useState<ExportPayload | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const lastQuestionRef = useRef("");
  // History sent with the in-flight question — captured at send time and reused on
  // retry so the retried turn never includes itself.
  const historyRef = useRef<HistoryTurn[]>([]);
  const endRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const toast = useToast();
  const reduceMotion = useReducedMotion();
  const t = useTranslations("chat");

  // Abort any in-flight stream if this conversation is unmounted (switched away).
  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  // Open the print dialog once <PrintAnswer> has painted, then clear so the
  // hidden container leaves the DOM.
  useEffect(() => {
    if (!printPayload) return;
    const id = requestAnimationFrame(() => {
      window.print();
      setPrintPayload(null);
    });
    return () => cancelAnimationFrame(id);
  }, [printPayload]);

  // Auto-grow the input up to ~5 lines, then scroll internally.
  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input]);

  // A starter question handed in from the doc viewer: send it straight away, then
  // signal it's consumed (clears the parent state so it won't refire). The
  // empty-guard means the cleared (null) re-render is a no-op. `submit` reads the
  // latest messages/scope because the effect re-runs exactly when a new question
  // arrives, capturing the current closure.
  useEffect(() => {
    if (!pendingQuestion) return;
    submit(pendingQuestion);
    onPendingConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fire only on a new pending question, not on every submit() identity change
  }, [pendingQuestion, onPendingConsumed]);

  const updateLast = (fn: (msg: Message) => Message) =>
    setMessages((m) => {
      const copy = [...m];
      copy[copy.length - 1] = fn(copy[copy.length - 1]);
      return copy;
    });

  // Record a 👍/👎 vote on a persisted answer (keyed by its ordinal). Optimistic:
  // update the chip, persist, and revert + toast on failure. Clicking the active
  // thumb again clears the vote.
  const vote = (
    ordinal: number,
    current: -1 | 1 | null | undefined,
    choice: "up" | "down",
  ) => {
    const value = choice === "up" ? 1 : -1;
    const next: -1 | 1 | null = current === value ? null : value;
    const prev: -1 | 1 | null = current ?? null;
    const setFeedback = (fb: -1 | 1 | null) =>
      setMessages((m) =>
        m.map((msg) => (msg.ordinal === ordinal ? { ...msg, feedback: fb } : msg)),
      );
    setFeedback(next);
    setMessageFeedback(
      conversationId,
      ordinal,
      next === 1 ? "up" : next === -1 ? "down" : null,
    ).catch(() => {
      setFeedback(prev);
      toast({ message: t("feedbackError"), variant: "error" });
    });
  };

  // Keep the newest message in view as it streams.
  useEffect(() => {
    endRef.current?.scrollIntoView({
      behavior: reduceMotion ? "auto" : "smooth",
      block: "end",
    });
  }, [messages, reduceMotion]);

  async function ask(question: string, history: HistoryTurn[]) {
    setBusy(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await streamQuery(
        question,
        {
          onCitations: (citations) =>
            updateLast((msg) => ({ ...msg, citations })),
          onToken: (delta) =>
            updateLast((msg) => ({ ...msg, content: msg.content + delta })),
          onDone: (meta) => {
            setBusy(false);
            // The streamed answer's persisted ordinal — needed to attach feedback.
            if (meta.ordinal != null)
              updateLast((msg) => ({ ...msg, ordinal: meta.ordinal! }));
          },
        },
        ctrl.signal,
        documentIds,
        history,
        conversationId,
      );
    } catch {
      setBusy(false);
      if (ctrl.signal.aborted) return; // user stopped — keep partial answer
      updateLast((msg) => ({ ...msg, error: true }));
      toast({
        message: t("errorToast"),
        variant: "error",
        action: { label: t("retry"), onClick: retry },
      });
    }
  }

  // A new chat starts with an empty scope (`[]`) and must attach ≥1 document
  // before it can ask. Legacy chats (`undefined`) query all docs, so they pass.
  const scopeEmpty = Array.isArray(documentIds) && documentIds.length === 0;

  function submit(raw: string) {
    const question = raw.trim();
    if (!question || busy || scopeEmpty) return;
    setInput("");
    lastQuestionRef.current = question;
    // Capture history from the completed turns BEFORE appending the new pair.
    historyRef.current = buildHistory(messages);
    setMessages((m) => [
      ...m,
      { role: "user", content: question },
      { role: "assistant", content: "", citations: [] },
    ]);
    ask(question, historyRef.current);
  }

  function send() {
    submit(input);
  }

  function retry() {
    const question = lastQuestionRef.current;
    if (!question || busy || scopeEmpty) return;
    updateLast((msg) => ({ ...msg, content: "", citations: [], error: false }));
    ask(question, historyRef.current);
  }

  function stop() {
    abortRef.current?.abort();
    setBusy(false);
  }

  return (
    <div className="flex h-full flex-col bg-background">
      <div className="flex items-center gap-2 border-b border-border bg-surface px-3 py-2">
        <ScopePicker documentIds={documentIds} onChange={onChangeDocumentIds} />
      </div>

      <div className="flex-1 space-y-4 overflow-auto p-4">
        {messages.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
            <MessagesSquare
              className="h-7 w-7 text-muted-foreground"
              aria-hidden
            />
            <p className="text-sm font-medium text-foreground">
              {t("emptyTitle")}
            </p>
            <p className="max-w-xs text-xs text-muted-foreground">
              {t.rich("emptyBody", {
                cite: (chunks) => (
                  <span className="font-semibold text-citation-foreground">
                    {chunks}
                  </span>
                ),
              })}
            </p>
          </div>
        )}

        {messages.map((m, i) => {
          const isLast = i === messages.length - 1;
          if (m.role === "user") {
            return (
              <motion.div
                key={i}
                initial={reduceMotion ? false : { opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2, ease: "easeOut" }}
                className="flex justify-end"
              >
                <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-sm bg-accent px-4 py-2 text-sm text-accent-foreground">
                  {m.content}
                </div>
              </motion.div>
            );
          }
          return (
            <motion.div
              key={i}
              initial={reduceMotion ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.2, ease: "easeOut" }}
              aria-live={isLast && busy ? "polite" : undefined}
              className="max-w-[90%] text-sm leading-relaxed text-foreground"
            >
              {m.content ? (
                <p className="whitespace-pre-wrap break-words">
                  <AnswerText
                    text={m.content}
                    citations={m.citations ?? []}
                    onCite={onCite}
                  />
                  {isLast && busy && (
                    <span
                      className="ml-0.5 inline-block h-4 w-[2px] translate-y-0.5 animate-caret bg-accent align-middle"
                      aria-hidden
                    />
                  )}
                </p>
              ) : m.error ? (
                <div className="flex items-center gap-2 text-muted-foreground">
                  <span>{t("couldntGetAnswer")}</span>
                  <button
                    onClick={retry}
                    className="inline-flex items-center gap-1 rounded font-medium text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  >
                    <RotateCw className="h-3.5 w-3.5" aria-hidden />
                    {t("retry")}
                  </button>
                </div>
              ) : (
                <span className="inline-flex items-center gap-2 text-muted-foreground">
                  <span
                    className="h-3 w-[2px] animate-caret bg-muted-foreground"
                    aria-hidden
                  />
                  {t("thinking")}
                </span>
              )}
              {/* Where the answer came from. Rendered only once streaming has
                  finished, so the list doesn't churn as markers arrive. */}
              {m.content && !m.error && !(isLast && busy) && (
                <AnswerSources
                  text={m.content}
                  citations={m.citations ?? []}
                  onCite={onCite}
                />
              )}
              {/* Rate / export a completed, persisted answer. Hidden while it's
                  still streaming and for errored/unsaved turns. */}
              {m.content && !m.error && m.ordinal != null && !(isLast && busy) && (
                <div className="mt-1.5 flex items-center gap-1">
                  <FeedbackButtons
                    value={m.feedback}
                    onVote={(choice) => vote(m.ordinal!, m.feedback, choice)}
                  />
                  <ExportMenu
                    question={messages[i - 1]?.content ?? ""}
                    answer={m.content}
                    citations={m.citations ?? []}
                    onPrint={setPrintPayload}
                  />
                </div>
              )}
            </motion.div>
          );
        })}
        <div ref={endRef} />
      </div>

      <div className="border-t border-border bg-surface p-3">
        {scopeEmpty && (
          <p className="mb-2 text-xs text-muted-foreground">{t("scopeHint")}</p>
        )}
        <div className="flex items-end gap-2">
          <textarea
            ref={taRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
            rows={1}
            disabled={scopeEmpty}
            placeholder={t("placeholder")}
            title={t("inputTitle")}
            className="max-h-32 flex-1 resize-none overflow-y-auto rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground outline-none transition-colors placeholder:text-muted-foreground focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-60"
            aria-label={t("inputAria")}
          />
          {busy ? (
            <Button variant="secondary" onClick={stop} aria-label={t("stopAria")}>
              <Square className="h-4 w-4 fill-current" aria-hidden />
              {t("stop")}
            </Button>
          ) : (
            <Button
              onClick={send}
              disabled={!input.trim() || scopeEmpty}
              aria-label={t("sendAria")}
            >
              <Send className="h-4 w-4" aria-hidden />
              {t("send")}
            </Button>
          )}
        </div>
      </div>

      {/* Hidden on screen; rendered only while printing one answer to PDF. */}
      {printPayload && (
        <PrintAnswer
          question={printPayload.question}
          answer={printPayload.answer}
          citations={printPayload.citations}
        />
      )}
    </div>
  );
}
