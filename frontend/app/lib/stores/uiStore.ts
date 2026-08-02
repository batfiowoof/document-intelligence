"use client";

import { create } from "zustand";
import { refineHighlight, type BBoxRect, type Citation } from "@/app/lib/api";

/** Source-viewer highlight. Char offsets index into the document's extracted
 *  text; `bbox` carries PDF rects for the overlay (null falls back to text). */
export interface Highlight {
  charStart: number;
  charEnd: number;
  page: number;
  bbox: BBoxRect[] | null;
  /** Bumped each click so repeated clicks on the same citation re-scroll + re-pulse. */
  nonce: number;
}

export interface SourceView {
  documentId: string;
  /** Present when opened from a citation; null when browsing the whole doc. */
  highlight: Highlight | null;
}

export type Tab = "chat" | "source";

const SPLIT_KEY = "chatViewerSplit";
const MIN_RATIO = 0.2;
const MAX_RATIO = 0.8;

// Each citation click gets an id; a slow refine only applies if its click is
// still the latest, so a stale refine can't clobber a newer click. Kept as a
// module-level counter (non-reactive) — preserves the old citeReqRef guard.
let citeReq = 0;

interface UIState {
  source: SourceView | null;
  tab: Tab;
  drawerOpen: boolean;
  activeCollectionId: string | null;
  /** A starter question handed Source → Chat (cleared once the input consumes it). */
  pendingQuestion: string | null;
  ratio: number;

  /** Citation click: instant coarse highlight, then refine against the answer
   *  sentence and tighten — guarded so a slow refine can't beat a newer click. */
  cite: (c: Citation, answerSentence?: string) => Promise<void>;
  /** Open a whole document (no highlight) and jump to the Source tab. */
  openDocument: (id: string) => void;
  /** Jump to a section from the outline: highlight its whole char range.
   *  Unlike `cite` there is no refine step — the user asked for the section, so
   *  narrowing it to a sentence would be wrong. */
  openSection: (
    documentId: string,
    section: { char_start: number; char_end: number; page: number },
  ) => void;
  /** Close the source viewer and return to the Chat tab. */
  closeSource: () => void;
  /** Drop the open source if it points at `id` (used after a doc is deleted). */
  clearDocument: (id: string) => void;
  /** Hand a starter question to the chat input and switch to the Chat tab. */
  askQuestion: (q: string) => void;
  consumePendingQuestion: () => void;

  setTab: (tab: Tab) => void;
  setDrawerOpen: (open: boolean) => void;
  setActiveCollectionId: (id: string | null) => void;
  /** Update + persist the chat/viewer split ratio (best-effort localStorage). */
  setRatio: (r: number) => void;
  /** Post-mount read of the persisted ratio (avoids an SSR hydration mismatch on
   *  the inline CSS vars — never read localStorage at module load). */
  hydrateRatio: () => void;
}

export const useUIStore = create<UIState>((set) => ({
  source: null,
  tab: "chat",
  drawerOpen: false,
  activeCollectionId: null,
  pendingQuestion: null,
  ratio: 0.5,

  cite: async (c, answerSentence) => {
    const reqId = ++citeReq;
    // 1. Instant coarse highlight from the citation's own range.
    set({
      source: {
        documentId: c.document_id,
        highlight: {
          charStart: c.char_start,
          charEnd: c.char_end,
          page: c.page,
          bbox: c.bbox,
          nonce: Date.now(),
        },
      },
      tab: "source", // jump to the source on mobile (no-op visually on desktop)
    });

    // 2. Refine against the answer sentence at the [n] marker, then tighten.
    if (!answerSentence) return;
    try {
      const r = await refineHighlight(c.chunk_id, answerSentence);
      if (citeReq !== reqId) return; // superseded by a newer click
      if (!r.narrowed) return; // no-op narrow returns the whole chunk — keep coarse
      set({
        source: {
          documentId: c.document_id,
          highlight: {
            charStart: r.char_start,
            charEnd: r.char_end,
            page: r.page,
            bbox: r.bbox,
            nonce: Date.now(), // re-scroll + re-pulse to the tighter range
          },
        },
      });
    } catch {
      /* keep the coarse highlight — refine is best-effort */
    }
  },

  openDocument: (id) =>
    set({
      source: { documentId: id, highlight: null },
      tab: "source",
      drawerOpen: false,
    }),

  openSection: (documentId, section) =>
    set({
      source: {
        documentId,
        highlight: {
          charStart: section.char_start,
          charEnd: section.char_end,
          page: section.page,
          // Sections carry no bbox: their range spans many lines (and often
          // pages), so the text path highlights the range and the PDF path
          // scrolls to the section's start page.
          bbox: null,
          nonce: Date.now(),
        },
      },
      tab: "source",
    }),

  closeSource: () => set({ source: null, tab: "chat" }),

  clearDocument: (id) =>
    set((s) => (s.source?.documentId === id ? { source: null } : s)),

  askQuestion: (q) => set({ pendingQuestion: q, tab: "chat" }),

  consumePendingQuestion: () => set({ pendingQuestion: null }),

  setTab: (tab) => set({ tab }),
  setDrawerOpen: (drawerOpen) => set({ drawerOpen }),
  setActiveCollectionId: (activeCollectionId) => set({ activeCollectionId }),

  setRatio: (r) => {
    set({ ratio: r });
    try {
      localStorage.setItem(SPLIT_KEY, String(r));
    } catch {
      /* persistence is best-effort */
    }
  },

  hydrateRatio: () => {
    try {
      const stored = Number(localStorage.getItem(SPLIT_KEY));
      if (stored >= MIN_RATIO && stored <= MAX_RATIO) set({ ratio: stored });
    } catch {
      /* no stored ratio — keep the default */
    }
  },
}));

/** Reset user-specific UI state on auth user change (keeps `ratio` — it's a
 *  layout preference, not user data). Pairs with resetConversationStore. */
export function resetUIStore() {
  useUIStore.setState({
    source: null,
    tab: "chat",
    drawerOpen: false,
    activeCollectionId: null,
    pendingQuestion: null,
  });
}

export { MIN_RATIO, MAX_RATIO };
