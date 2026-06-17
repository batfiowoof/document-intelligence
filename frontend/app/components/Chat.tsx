"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { motion, useReducedMotion } from "framer-motion";
import { MessagesSquare, RotateCw, Send, Square } from "lucide-react";
import { streamQuery, type Citation } from "@/app/lib/api";
import type { Message } from "@/app/lib/useConversations";
import { Button } from "@/app/components/ui/Button";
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
  // Split on [n] markers, keeping the captured number.
  const parts = text.split(/\[(\d+)\]/g);
  return (
    <>
      {parts.map((part, i) => {
        if (i % 2 === 1) {
          const marker = Number(part);
          const citation = byMarker.get(marker);
          if (!citation) return <Fragment key={i}>[{part}]</Fragment>;
          return (
            <button
              key={i}
              onClick={() => onCite(citation, answerSentenceBefore(parts, i))}
              aria-label={t("citationAria", {
                marker,
                filename: citation.filename,
                page: citation.page,
              })}
              title={`${citation.filename} · p.${citation.page}\n${citation.snippet}`}
              className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-citation px-1.5 align-[0.05em] text-xs font-semibold text-citation-foreground transition-colors hover:brightness-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {marker}
            </button>
          );
        }
        return <Fragment key={i}>{part}</Fragment>;
      })}
    </>
  );
}

export function Chat({
  messages,
  setMessages,
  onCite,
  collectionId,
}: {
  messages: Message[];
  setMessages: (updater: (messages: Message[]) => Message[]) => void;
  onCite: (c: Citation, answerSentence?: string) => void;
  collectionId?: string | null;
}) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const lastQuestionRef = useRef("");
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

  async function ask(question: string) {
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
        collectionId,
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

  function send() {
    const question = input.trim();
    if (!question || busy) return;
    setInput("");
    lastQuestionRef.current = question;
    setMessages((m) => [
      ...m,
      { role: "user", content: question },
      { role: "assistant", content: "", citations: [] },
    ]);
    ask(question);
  }

  function retry() {
    const question = lastQuestionRef.current;
    if (!question || busy) return;
    updateLast((msg) => ({ ...msg, content: "", citations: [], error: false }));
    ask(question);
  }

  function stop() {
    abortRef.current?.abort();
    setBusy(false);
  }

  return (
    <div className="flex h-full flex-col bg-background">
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
            placeholder={t("placeholder")}
            title={t("inputTitle")}
            className="max-h-32 flex-1 resize-none overflow-y-auto rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground outline-none transition-colors placeholder:text-muted-foreground focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/40"
            aria-label={t("inputAria")}
          />
          {busy ? (
            <Button variant="secondary" onClick={stop} aria-label={t("stopAria")}>
              <Square className="h-4 w-4 fill-current" aria-hidden />
              {t("stop")}
            </Button>
          ) : (
            <Button onClick={send} disabled={!input.trim()} aria-label={t("sendAria")}>
              <Send className="h-4 w-4" aria-hidden />
              {t("send")}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
