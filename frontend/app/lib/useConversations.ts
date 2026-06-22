"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteConversation as deleteConversationApi,
  getConversation,
  listConversations,
  renameConversation as renameConversationApi,
  type Citation,
  type ConversationSummaryDTO,
} from "@/app/lib/api";

/** A single chat turn. Citations are immutable doc-id + char-offset references
 *  that stay resolvable as long as the document exists. JSON-serializable. */
export interface Message {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  error?: boolean;
  /** Per-conversation ordinal of the persisted turn. Present once the turn has
   *  been saved server-side (assistant turns get it from the stream's `done`
   *  event); answer feedback is keyed off it. */
  ordinal?: number;
  /** Persisted 👍/👎 vote on an assistant answer: 1 = up, -1 = down. */
  feedback?: -1 | 1 | null;
}

export interface StoredConversation {
  id: string;
  title: string;
  messages: Message[];
  /** Documents this chat is scoped to. New chats start `[]` (must pick before
   *  sending). Legacy/all-docs chats are `undefined` ("query all documents"). */
  documentIds?: string[];
  createdAt: number;
  updatedAt: number;
}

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

/** First line of the first question, trimmed to a tab-friendly length. Mirrors
 *  the server's `_derive_title` so the two agree on a freshly-titled chat. */
function deriveTitle(content: string): string {
  const firstLine = content.trim().split("\n")[0].trim();
  if (!firstLine) return NEW_CHAT_TITLE;
  return firstLine.length > 48 ? `${firstLine.slice(0, 48).trimEnd()}…` : firstLine;
}

/** Server summary → in-memory conversation (messages lazy-loaded on select).
 *  `document_ids: null` is the all-docs scope, which the client models as
 *  `undefined`. */
function fromSummary(dto: ConversationSummaryDTO): StoredConversation {
  return {
    id: dto.id,
    title: dto.title,
    messages: [],
    documentIds: dto.document_ids ?? undefined,
    createdAt: Date.parse(dto.created_at),
    updatedAt: Date.parse(dto.updated_at),
  };
}

/**
 * Server-backed conversation store (replaces the old localStorage one). The hook
 * interface is unchanged so page.tsx/Chat/Sidebar barely changed; what moved is
 * the persistence:
 *  - Reads: GET /conversations on mount (summaries), GET /conversations/{id} the
 *    first time a thread becomes active (messages, lazily).
 *  - Message writes: NOT here — the query endpoint persists both turns while it
 *    streams (it already has the answer text + raw citations).
 *  - Structural writes (rename/delete) hit the API best-effort; creation is lazy
 *    (the first query upserts the row), so a never-sent "New chat" stays local.
 *
 * SSR-safe: state starts empty (identical on server + first client render) and
 * fills in from the API in a post-mount effect.
 */
export function useConversations() {
  const [conversations, setConversations] = useState<StoredConversation[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [hydrated, setHydrated] = useState(false);
  // Ids whose messages have been fetched (or that are local-only, nothing to
  // fetch). Guards the lazy-load effect against refetching on every keystroke.
  const loadedRef = useRef<Set<string>>(new Set());

  // Load summaries after mount; seed a local empty chat when there are none (or
  // the backend is unreachable — persistence is best-effort, the UI still works).
  useEffect(() => {
    let cancelled = false;
    function seedEmpty() {
      const c = emptyConversation();
      loadedRef.current.add(c.id);
      setConversations([c]);
      setActiveId(c.id);
    }
    listConversations()
      .then((rows) => {
        if (cancelled) return;
        if (rows.length) {
          const convos = rows.map(fromSummary);
          setConversations(convos);
          setActiveId(convos[0].id);
        } else {
          seedEmpty();
        }
        setHydrated(true);
      })
      .catch(() => {
        if (cancelled) return;
        seedEmpty();
        setHydrated(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Lazy-load the active thread's messages the first time it's opened.
  useEffect(() => {
    const id = activeId;
    if (!id || loadedRef.current.has(id)) return;
    loadedRef.current.add(id); // mark up front so a slow fetch isn't re-issued
    let cancelled = false;
    getConversation(id)
      .then((full) => {
        if (cancelled) return;
        setConversations((prev) =>
          prev.map((c) =>
            c.id === id
              ? {
                  ...c,
                  title: full.title,
                  documentIds: full.document_ids ?? undefined,
                  messages: full.messages.map((m) => ({
                    role: m.role,
                    content: m.content,
                    citations: m.citations ?? undefined,
                    ordinal: m.ordinal,
                    feedback: m.feedback,
                  })),
                }
              : c,
          ),
        );
      })
      .catch(() => {
        /* 404 (never-sent local chat) or backend down — keep local state */
      });
    return () => {
      cancelled = true;
    };
  }, [activeId]);

  const active = conversations.find((c) => c.id === activeId) ?? null;

  // Local mutation of the active thread's messages (per-token streaming). The
  // server persists turns itself (query endpoint); this is the live UI copy.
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

  // Scope is persisted server-side by the query endpoint on the next turn (the
  // upsert syncs document_ids), so this is a local update only.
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
  // silently target a doc that no longer exists. Local-only; each chat's server
  // scope re-syncs on its next query.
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
      loadedRef.current.add(c.id); // local-only until the first query persists it
      setActiveId(c.id);
      return [c, ...prev];
    });
  }, []);

  const selectConversation = useCallback((id: string) => setActiveId(id), []);

  const renameConversation = useCallback((id: string, title: string) => {
    const next = title.trim();
    if (!next) return;
    renameConversationApi(id, next).catch(() => {
      /* best-effort — local rename still applies */
    });
    setConversations((prev) =>
      prev.map((c) => (c.id === id ? { ...c, title: next } : c)),
    );
  }, []);

  const deleteConversation = useCallback(
    (id: string) => {
      deleteConversationApi(id).catch(() => {
        /* best-effort — a never-persisted local chat 204s as a no-op anyway */
      });
      setConversations((prev) => {
        const next = prev.filter((c) => c.id !== id);
        if (next.length === 0) {
          const c = emptyConversation();
          loadedRef.current.add(c.id);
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
    renameConversation,
    deleteConversation,
  };
}
