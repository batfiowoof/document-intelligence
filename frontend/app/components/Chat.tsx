"use client";

import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Check,
  ChevronDown,
  Files,
  MessagesSquare,
  Minus,
  RotateCw,
  Send,
  Square,
} from "lucide-react";
import {
  listCollections,
  listDocuments,
  streamQuery,
  type Citation,
  type Collection,
  type DocumentItem,
  type HistoryTurn,
} from "@/app/lib/api";
import type { Message } from "@/app/lib/useConversations";
import { Button } from "@/app/components/ui/Button";
import { cn } from "@/app/components/ui/cn";
import { useToast } from "@/app/components/ui/Toast";

/** The answer sentence ending at the marker token `parts[i]` — the prose the
 * model wrote just before `[n]`. Used to re-narrow the highlight to exactly the
 * cited text (a far better signal than the original question). */
function answerSentenceBefore(parts: string[], i: number): string {
  let prefix = "";
  for (let j = 0; j < i; j++) {
    prefix += j % 2 === 0 ? parts[j] : `[${parts[j]}]`;
  }
  const plain = prefix.replace(/\[\d+\]/g, " ");
  const sentences = plain
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return sentences.length ? sentences[sentences.length - 1] : plain.trim();
}

/** English stopwords (mirrors backend `app/rag/highlight.py`) — stripped before
 * the citation-relevance overlap check below. */
const STOPWORDS = new Set(
  "a an and are as at be by for from has have how in is it its of on or that the this to was were what when where which who why will with you your".split(
    " ",
  ),
);
/** Significant lowercased word tokens. Unicode-aware (`\p{L}`) so Bulgarian text
 * tokenizes too, not just ASCII. */
function keywords(text: string): Set<string> {
  const out = new Set<string>();
  for (const m of text.toLowerCase().matchAll(/[\p{L}\p{N}]+/gu)) {
    if (!STOPWORDS.has(m[0])) out.add(m[0]);
  }
  return out;
}
function overlap(a: Set<string>, b: Set<string>): number {
  let n = 0;
  for (const w of a) if (b.has(w)) n++;
  return n;
}
/** A citation chip renders only if its passage shares at least this many keywords
 * with the claim sentence. The local model mislabels which `[n]` supports a claim
 * ~30% of the time; wrong passages overlap ~0 keywords with the claim, correct
 * ones many — so this gate drops most bogus chips while keeping the real ones
 * (measured: precision ~70% → ~86%, ~14% of correct citations lost). */
const CITATION_MIN_OVERLAP = 2;

/** When the model labels a claim with one `[n]` but the supporting text actually
 * lives in a *different* retrieved chunk (common: the 150-char chunk overlap
 * duplicates a passage across two chunks, and the model points at the tail copy
 * that only holds an orphan fragment), re-route the chip to the chunk whose
 * passage best matches the claim. Only override the model's chunk when another
 * one wins by at least this keyword margin — a near-tie keeps the model's choice
 * so we never send the user somewhere the model didn't point without clear cause. */
const REROUTE_MARGIN = 3;

/** Resolve which retrieved chunk a marker's chip should point at. Defaults to the
 * model-labeled chunk, but re-routes to a clearly-better-overlapping chunk among
 * all retrieved citations (see `REROUTE_MARGIN`). */
function resolveCitation(
  labeled: Citation,
  claim: string,
  citations: Citation[],
): Citation {
  const claimKw = keywords(claim);
  const labeledScore = overlap(claimKw, keywords(labeled.content));
  let best = labeled;
  let bestScore = labeledScore;
  for (const c of citations) {
    if (c === labeled) continue;
    const s = overlap(claimKw, keywords(c.content));
    if (s > bestScore) {
      best = c;
      bestScore = s;
    }
  }
  return bestScore - labeledScore >= REROUTE_MARGIN ? best : labeled;
}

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
  const byMarker = new Map(citations.map((c) => [c.marker, c]));
  // The model often wraps a marker in prose parentheses, e.g. "([1])" or
  // "([2][3])". Strip a paren that wraps *only* citation markers so chips don't
  // render as "(1)"; other parentheses are left untouched.
  const cleaned = text.replace(/\(\s*(\[\d+\](?:\s*\[\d+\])*)\s*\)/g, "$1");
  // Split on [n] markers, keeping the captured number.
  const parts = cleaned.split(/\[(\d+)\]/g);

  // Pre-pass: decide which marker parts actually render and assign incremental,
  // first-appearance display numbers. The raw `marker` is the chunk's retrieval
  // rank, so it comes out repeated / out of order (1, 1, 2, 2, 3); here each
  // distinct source gets the next number in reading order, and a source cited
  // again reuses its number (academic style). Validity + relevance gates run
  // here so only rendered chips consume a number.
  const rendered = new Map<
    number,
    { citation: Citation; display: number; claim: string }
  >();
  // Keyed by the *resolved* chunk id (not the raw marker) so two prose markers
  // that re-route to the same chunk collapse to one display number (academic
  // style), and a re-routed chip reuses the number of an earlier chip on its
  // chunk.
  const displayByChunk = new Map<string, number>();
  let counter = 0;
  for (let i = 1; i < parts.length; i += 2) {
    const marker = Number(parts[i]);
    const labeled = byMarker.get(marker);
    // The model occasionally invents an out-of-range marker (e.g. [4] when only
    // 3 passages exist) — it resolves to no citation, so drop it.
    if (!labeled) continue;
    const claim = answerSentenceBefore(parts, i);
    // Re-route the chip to the chunk that actually supports the claim when the
    // model mislabeled it (see resolveCitation), then relevance-gate the result.
    const citation = resolveCitation(labeled, claim, citations);
    // Relevance gate: hide a chip whose passage doesn't lexically support the
    // claim sentence — the local model frequently cites the wrong `[n]`.
    if (
      overlap(keywords(claim), keywords(citation.content)) < CITATION_MIN_OVERLAP
    )
      continue;
    let display = displayByChunk.get(citation.chunk_id);
    if (display === undefined) {
      display = ++counter;
      displayByChunk.set(citation.chunk_id, display);
    }
    rendered.set(i, { citation, display, claim });
  }

  // Collapse runs of adjacent markers that resolve to the same source. The model
  // often hedges a single claim with two markers (e.g. "[1][3]") that — because
  // the chunk overlap duplicates a passage across chunks — re-route to the same
  // chunk and share a display number. Rendering "[1][1]" is just noise, so when
  // consecutive rendered chips have the same display number and only whitespace
  // separates them in the prose, keep the first and drop the rest.
  const markerIdx: number[] = [];
  for (let i = 1; i < parts.length; i += 2) if (rendered.has(i)) markerIdx.push(i);
  let lastKept = markerIdx[0];
  for (let k = 1; k < markerIdx.length; k++) {
    const cur = markerIdx[k];
    // Visible prose between the last kept chip and this one — even (text) parts
    // only, so a collapsed marker's bare digit doesn't count as separating text.
    let between = "";
    for (let j = lastKept + 1; j < cur; j++) if (j % 2 === 0) between += parts[j];
    if (
      between.trim() === "" &&
      rendered.get(lastKept)!.display === rendered.get(cur)!.display
    ) {
      rendered.delete(cur);
    } else {
      lastKept = cur;
    }
  }

  return (
    <>
      {parts.map((part, i) => {
        if (i % 2 === 1) {
          const info = rendered.get(i);
          if (!info) return null;
          const { citation, display, claim } = info;
          return (
            <button
              key={i}
              onClick={() => onCite(citation, claim)}
              aria-label={t("citationAria", {
                marker: display,
                filename: citation.filename,
                page: citation.page,
              })}
              className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-citation px-1.5 align-[0.05em] text-xs font-semibold text-citation-foreground transition-colors hover:brightness-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {display}
            </button>
          );
        }
        return <Fragment key={i}>{part}</Fragment>;
      })}
    </>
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

export function Chat({
  messages,
  setMessages,
  onCite,
  documentIds,
  onChangeDocumentIds,
}: {
  messages: Message[];
  setMessages: (updater: (messages: Message[]) => Message[]) => void;
  onCite: (c: Citation, answerSentence?: string) => void;
  documentIds: string[] | undefined;
  onChangeDocumentIds: (ids: string[]) => void;
}) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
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

  // Auto-grow the input up to ~5 lines, then scroll internally.
  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input]);

  const updateLast = (fn: (msg: Message) => Message) =>
    setMessages((m) => {
      const copy = [...m];
      copy[copy.length - 1] = fn(copy[copy.length - 1]);
      return copy;
    });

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
          onDone: () => setBusy(false),
        },
        ctrl.signal,
        documentIds,
        history,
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

  function send() {
    const question = input.trim();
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
    </div>
  );
}
