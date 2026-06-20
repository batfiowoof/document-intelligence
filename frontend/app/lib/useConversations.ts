"use client";

import { useCallback, useEffect, useState } from "react";
import type { Citation } from "@/app/lib/api";

/** A single chat turn. Citations are immutable doc-id + char-offset references
 *  that stay resolvable as long as the document exists. JSON-serializable. */
export interface Message {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  error?: boolean;
}

export interface StoredConversation {
  id: string;
  title: string;
  messages: Message[];
  /** Documents this chat is scoped to. New chats start `[]` (must pick before
   *  sending). Legacy chats persisted before this field exists load as
   *  `undefined`, which means "query all documents" (backward compatible). */
  documentIds?: string[];
  createdAt: number;
  updatedAt: number;
}

const STORAGE_KEY = "conversations";
const NEW_CHAT_TITLE = "New chat";

function emptyConversation(): StoredConversation {
  const now = Date.now();
  return {
    id: crypto.randomUUID(),
    title: NEW_CHAT_TITLE,
    messages: [],
    documentIds: [],
    createdAt: now,
    updatedAt: now,
  };
}

/** First line of the first question, trimmed to a tab-friendly length. */
function deriveTitle(content: string): string {
  const firstLine = content.trim().split("\n")[0].trim();
  if (!firstLine) return NEW_CHAT_TITLE;
  return firstLine.length > 48 ? `${firstLine.slice(0, 48).trimEnd()}…` : firstLine;
}

interface Persisted {
  conversations: StoredConversation[];
  activeId: string;
}

function readStorage(): Persisted | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Persisted;
    if (!parsed || !Array.isArray(parsed.conversations)) return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeStorage(data: Persisted) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch {
    /* quota or private mode — persistence is best-effort */
  }
}

/**
 * Client-side conversation store backed by localStorage.
 *
 * SSR-safe: state starts empty (identical on server + first client render to
 * avoid a hydration mismatch); persisted conversations load in a post-mount
 * effect, mirroring the pre-paint theme script in layout.tsx.
 */
export function useConversations() {
  const [conversations, setConversations] = useState<StoredConversation[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [hydrated, setHydrated] = useState(false);

  // Load (or seed) after mount — never during render, to keep SSR + first
  // client render identical (empty) and avoid a hydration mismatch.
  useEffect(() => {
    const loaded = readStorage();
    /* eslint-disable react-hooks/set-state-in-effect -- one-time hydration from localStorage */
    if (loaded && loaded.conversations.length) {
      setConversations(loaded.conversations);
      const valid = loaded.conversations.some((c) => c.id === loaded.activeId);
      setActiveId(valid ? loaded.activeId : loaded.conversations[0].id);
    } else {
      const c = emptyConversation();
      setConversations([c]);
      setActiveId(c.id);
    }
    setHydrated(true);
    /* eslint-enable react-hooks/set-state-in-effect */
  }, []);

  // Persist (debounced) so per-token streaming writes don't thrash storage.
  useEffect(() => {
    if (!hydrated) return;
    const t = setTimeout(() => writeStorage({ conversations, activeId }), 300);
    return () => clearTimeout(t);
  }, [conversations, activeId, hydrated]);

  const active = conversations.find((c) => c.id === activeId) ?? null;

  const setActiveMessages = useCallback(
    (updater: (messages: Message[]) => Message[]) => {
      setConversations((prev) =>
        prev.map((c) => {
          if (c.id !== activeId) return c;
          const messages = updater(c.messages);
          let title = c.title;
          if (title === NEW_CHAT_TITLE) {
            const firstUser = messages.find((m) => m.role === "user");
            if (firstUser) title = deriveTitle(firstUser.content);
          }
          return { ...c, messages, title, updatedAt: Date.now() };
        }),
      );
    },
    [activeId],
  );

  const setActiveDocumentIds = useCallback(
    (ids: string[]) => {
      setConversations((prev) =>
        prev.map((c) =>
          c.id === activeId
            ? { ...c, documentIds: ids, updatedAt: Date.now() }
            : c,
        ),
      );
    },
    [activeId],
  );

  // Prune a deleted document's id from every chat's scope so a query can't
  // silently target a doc that no longer exists.
  const removeDocumentEverywhere = useCallback((docId: string) => {
    setConversations((prev) =>
      prev.map((c) =>
        c.documentIds?.includes(docId)
          ? { ...c, documentIds: c.documentIds.filter((id) => id !== docId) }
          : c,
      ),
    );
  }, []);

  const newConversation = useCallback(() => {
    setConversations((prev) => {
      // Reuse an existing untouched "New chat" instead of piling up empties.
      const existingEmpty = prev.find(
        (c) => c.title === NEW_CHAT_TITLE && c.messages.length === 0,
      );
      if (existingEmpty) {
        setActiveId(existingEmpty.id);
        return prev;
      }
      const c = emptyConversation();
      setActiveId(c.id);
      return [c, ...prev];
    });
  }, []);

  const selectConversation = useCallback((id: string) => setActiveId(id), []);

  const deleteConversation = useCallback(
    (id: string) => {
      setConversations((prev) => {
        const next = prev.filter((c) => c.id !== id);
        if (next.length === 0) {
          const c = emptyConversation();
          setActiveId(c.id);
          return [c];
        }
        if (id === activeId) setActiveId(next[0].id);
        return next;
      });
    },
    [activeId],
  );

  return {
    conversations,
    activeId,
    active,
    hydrated,
    setActiveMessages,
    setActiveDocumentIds,
    removeDocumentEverywhere,
    newConversation,
    selectConversation,
    deleteConversation,
  };
}
