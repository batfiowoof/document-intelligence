"use client";

import { useEffect } from "react";
import { create } from "zustand";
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

// Ids whose messages have been fetched (or that are local-only, nothing to
// fetch). Non-reactive — guards the lazy-load against refetching on every
// keystroke. Preserves the old `loadedRef` Set.
const loaded = new Set<string>();
// Mount bootstrap runs once even under React StrictMode's double-invoke.
let bootstrapped = false;

interface ConversationState {
  conversations: StoredConversation[];
  activeId: string;
  hydrated: boolean;

  /** Local mutation of the active thread's messages (per-token streaming). The
   *  server persists turns itself (query endpoint); this is the live UI copy. */
  setActiveMessages: (updater: (messages: Message[]) => Message[]) => void;
  /** Scope is persisted server-side by the next query (the upsert syncs
   *  document_ids) — this is a local update only. */
  setActiveDocumentIds: (ids: string[]) => void;
  /** Prune a deleted document's id from every chat's scope. Local-only; each
   *  chat's server scope re-syncs on its next query. */
  removeDocumentEverywhere: (docId: string) => void;
  newConversation: () => void;
  selectConversation: (id: string) => void;
  renameConversation: (id: string, title: string) => void;
  deleteConversation: (id: string) => void;

  /** Mount-time load of summaries; seeds a local empty chat when there are none
   *  (or the backend is unreachable — persistence is best-effort). Runs once. */
  bootstrap: () => Promise<void>;
  /** Lazy-load a thread's messages the first time it's opened. */
  loadMessages: (id: string) => Promise<void>;
}

export const useConversationStore = create<ConversationState>((set, get) => {
  function seedEmpty() {
    const c = emptyConversation();
    loaded.add(c.id);
    set({ conversations: [c], activeId: c.id, hydrated: true });
  }

  return {
    conversations: [],
    activeId: "",
    hydrated: false,

    setActiveMessages: (updater) =>
      set((state) => ({
        conversations: state.conversations.map((c) => {
          if (c.id !== state.activeId) return c;
          const messages = updater(c.messages);
          let title = c.title;
          if (title === NEW_CHAT_TITLE) {
            const firstUser = messages.find((m) => m.role === "user");
            if (firstUser) title = deriveTitle(firstUser.content);
          }
          return { ...c, messages, title, updatedAt: Date.now() };
        }),
      })),

    setActiveDocumentIds: (ids) =>
      set((state) => ({
        conversations: state.conversations.map((c) =>
          c.id === state.activeId
            ? { ...c, documentIds: ids, updatedAt: Date.now() }
            : c,
        ),
      })),

    removeDocumentEverywhere: (docId) =>
      set((state) => ({
        conversations: state.conversations.map((c) =>
          c.documentIds?.includes(docId)
            ? { ...c, documentIds: c.documentIds.filter((id) => id !== docId) }
            : c,
        ),
      })),

    newConversation: () => {
      const { conversations } = get();
      // Reuse an existing untouched "New chat" instead of piling up empties.
      const existingEmpty = conversations.find(
        (c) => c.title === NEW_CHAT_TITLE && c.messages.length === 0,
      );
      if (existingEmpty) {
        set({ activeId: existingEmpty.id });
        return;
      }
      const c = emptyConversation();
      loaded.add(c.id); // local-only until the first query persists it
      set({ conversations: [c, ...conversations], activeId: c.id });
    },

    selectConversation: (id) => set({ activeId: id }),

    renameConversation: (id, title) => {
      const next = title.trim();
      if (!next) return;
      renameConversationApi(id, next).catch(() => {
        /* best-effort — local rename still applies */
      });
      set((state) => ({
        conversations: state.conversations.map((c) =>
          c.id === id ? { ...c, title: next } : c,
        ),
      }));
    },

    deleteConversation: (id) => {
      deleteConversationApi(id).catch(() => {
        /* best-effort — a never-persisted local chat 204s as a no-op anyway */
      });
      set((state) => {
        const next = state.conversations.filter((c) => c.id !== id);
        if (next.length === 0) {
          const c = emptyConversation();
          loaded.add(c.id);
          return { conversations: [c], activeId: c.id };
        }
        const activeId =
          id === state.activeId ? next[0].id : state.activeId;
        return { conversations: next, activeId };
      });
    },

    bootstrap: async () => {
      if (bootstrapped) return;
      bootstrapped = true;
      try {
        const rows = await listConversations();
        if (rows.length) {
          const convos = rows.map(fromSummary);
          set({ conversations: convos, activeId: convos[0].id, hydrated: true });
        } else {
          seedEmpty();
        }
      } catch {
        seedEmpty();
      }
    },

    loadMessages: async (id) => {
      if (!id || loaded.has(id)) return;
      loaded.add(id); // mark up front so a slow fetch isn't re-issued
      try {
        const full = await getConversation(id);
        set((state) => ({
          conversations: state.conversations.map((c) =>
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
        }));
      } catch {
        /* 404 (never-sent local chat) or backend down — keep local state */
      }
    },
  };
});

/** Reset to the pristine pre-mount state. Called on auth user change (sign
 *  in/out) so one user's conversations never leak into another's session — the
 *  store is a module singleton that outlives the page, so the mount-once
 *  `bootstrapped` guard and the `loaded` dedup set must be cleared too. */
export function resetConversationStore() {
  loaded.clear();
  bootstrapped = false;
  useConversationStore.setState({
    conversations: [],
    activeId: "",
    hydrated: false,
  });
}

/** The active conversation (or null). Referentially stable while it's unchanged. */
export function useActiveConversation(): StoredConversation | null {
  return useConversationStore(
    (s) => s.conversations.find((c) => c.id === s.activeId) ?? null,
  );
}

/**
 * Drives the store's mount-time hydration and per-thread lazy load. Call once
 * (in page.tsx). Kept as a hook so the effect timing matches the old
 * `useConversations` exactly: summaries on mount, messages when `activeId`
 * first changes to a not-yet-loaded thread.
 */
export function useConversationsBootstrap() {
  const bootstrap = useConversationStore((s) => s.bootstrap);
  const loadMessages = useConversationStore((s) => s.loadMessages);
  const activeId = useConversationStore((s) => s.activeId);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  useEffect(() => {
    if (activeId) loadMessages(activeId);
  }, [activeId, loadMessages]);
}
