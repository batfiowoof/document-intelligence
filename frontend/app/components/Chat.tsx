"use client";

import { Fragment, useRef, useState } from "react";
import { streamQuery, type Citation } from "@/app/lib/api";

interface Message {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
}

function AnswerText({
  text,
  citations,
  onCite,
}: {
  text: string;
  citations: Citation[];
  onCite: (c: Citation) => void;
}) {
  const byMarker = new Map(citations.map((c) => [c.marker, c]));
  // Split on [n] markers, keeping the captured number.
  const parts = text.split(/\[(\d+)\]/g);
  return (
    <p className="whitespace-pre-wrap leading-relaxed">
      {parts.map((part, i) => {
        if (i % 2 === 1) {
          const marker = Number(part);
          const citation = byMarker.get(marker);
          if (!citation) return <Fragment key={i}>[{part}]</Fragment>;
          return (
            <button
              key={i}
              onClick={() => onCite(citation)}
              title={`${citation.filename} · p.${citation.page}\n${citation.snippet}`}
              className="mx-0.5 inline-flex items-center rounded bg-blue-100 px-1.5 text-xs font-medium text-blue-700 align-baseline hover:bg-blue-200 dark:bg-blue-500/20 dark:text-blue-300"
            >
              {marker}
            </button>
          );
        }
        return <Fragment key={i}>{part}</Fragment>;
      })}
    </p>
  );
}

export function Chat({ onCite }: { onCite: (c: Citation) => void }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  async function send() {
    const question = input.trim();
    if (!question || busy) return;
    setInput("");
    setBusy(true);
    setMessages((m) => [
      ...m,
      { role: "user", content: question },
      { role: "assistant", content: "", citations: [] },
    ]);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    const updateLast = (fn: (msg: Message) => Message) =>
      setMessages((m) => {
        const copy = [...m];
        copy[copy.length - 1] = fn(copy[copy.length - 1]);
        return copy;
      });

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
      );
    } catch {
      updateLast((msg) => ({
        ...msg,
        content: msg.content || "Something went wrong.",
      }));
      setBusy(false);
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-4 overflow-auto p-4">
        {messages.length === 0 && (
          <p className="text-sm text-neutral-500">
            Ask a question about your documents.
          </p>
        )}
        {messages.map((m, i) =>
          m.role === "user" ? (
            <div key={i} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl bg-neutral-900 px-4 py-2 text-sm text-white dark:bg-neutral-100 dark:text-black">
                {m.content}
              </div>
            </div>
          ) : (
            <div key={i} className="text-sm">
              {m.content ? (
                <AnswerText
                  text={m.content}
                  citations={m.citations ?? []}
                  onCite={onCite}
                />
              ) : (
                <span className="text-neutral-400">thinking…</span>
              )}
            </div>
          ),
        )}
      </div>
      <div className="border-t border-neutral-200 p-3 dark:border-neutral-800">
        <div className="flex gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && send()}
            placeholder="Ask about your documents…"
            className="flex-1 rounded-lg border border-neutral-300 bg-transparent px-3 py-2 text-sm outline-none focus:border-neutral-500 dark:border-neutral-700"
          />
          <button
            onClick={send}
            disabled={busy}
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
          >
            {busy ? "…" : "Send"}
          </button>
        </div>
      </div>
    </div>
  );
}
