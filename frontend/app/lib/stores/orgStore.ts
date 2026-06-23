"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { OrgSummary } from "@/app/lib/api";

/**
 * Team/org state (Zustand, mirroring conversationStore/uiStore). Holds the orgs
 * the user belongs to, which one is active, and the caller's role there. The
 * active org id is read synchronously by `api.ts` (`getState().activeOrgId`) to
 * send the `X-Org-Id` header — the server verifies membership before trusting it.
 *
 * Only `activeOrgId` is persisted (the org list is refetched on mount); selecting
 * an org wipes the conversation/UI stores via the caller so one org's chats never
 * bleed into another (mirrors AuthProvider's user-change reset).
 */
interface OrgState {
  activeOrgId: string | null;
  orgs: OrgSummary[];
  /** Replace the org list (from GET /orgs); keeps the active id if still valid,
   *  else falls back to the server-reported active org, else the first org. */
  setOrgs: (orgs: OrgSummary[], serverActive?: string | null) => void;
  setActiveOrg: (id: string) => void;
  /** The caller's role in the active org, or null. */
  activeRole: () => string | null;
  activeName: () => string | null;
  reset: () => void;
}

export const useOrgStore = create<OrgState>()(
  persist(
    (set, get) => ({
      activeOrgId: null,
      orgs: [],
      setOrgs: (orgs, serverActive) =>
        set((s) => {
          const ids = new Set(orgs.map((o) => o.org_id));
          const active =
            (s.activeOrgId && ids.has(s.activeOrgId) ? s.activeOrgId : null) ??
            (serverActive && ids.has(serverActive) ? serverActive : null) ??
            orgs[0]?.org_id ??
            null;
          return { orgs, activeOrgId: active };
        }),
      setActiveOrg: (id) => set({ activeOrgId: id }),
      activeRole: () => {
        const s = get();
        return s.orgs.find((o) => o.org_id === s.activeOrgId)?.role ?? null;
      },
      activeName: () => {
        const s = get();
        return s.orgs.find((o) => o.org_id === s.activeOrgId)?.name ?? null;
      },
      reset: () => set({ activeOrgId: null, orgs: [] }),
    }),
    { name: "org-store", partialize: (s) => ({ activeOrgId: s.activeOrgId }) },
  ),
);

/** Reset on auth user change (called by AuthProvider), clearing persisted state. */
export function resetOrgStore() {
  useOrgStore.getState().reset();
}
