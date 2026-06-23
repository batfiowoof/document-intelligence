"use client";

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { Session, User } from "@supabase/supabase-js";
import { supabase } from "@/app/lib/supabase";
import { resetConversationStore } from "@/app/lib/stores/conversationStore";
import { resetUIStore } from "@/app/lib/stores/uiStore";
import { resetOrgStore } from "@/app/lib/stores/orgStore";

interface AuthValue {
  session: Session | null;
  user: User | null;
  /** False once the initial session has been resolved. */
  loading: boolean;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

/** Read the current auth state. Must be used within <AuthProvider>. */
export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within an AuthProvider");
  return ctx;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  // When Supabase isn't configured (local dev), there is no session and we are
  // never loading — the app renders straight through (see AuthGate).
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(Boolean(supabase));
  // The stores are module singletons that outlive the page; wipe them when the
  // signed-in user changes (sign in/out/switch) so one tenant's conversations
  // never leak into another's. `undefined` = not yet resolved (skip the first
  // pass); a plain token refresh keeps the same id and is left alone.
  const prevUserId = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    if (!supabase) return;
    let active = true;

    const apply = (next: Session | null) => {
      const uid = next?.user?.id ?? null;
      if (prevUserId.current !== undefined && prevUserId.current !== uid) {
        resetConversationStore();
        resetUIStore();
        resetOrgStore();
      }
      prevUserId.current = uid;
      setSession(next);
      setLoading(false);
    };

    supabase.auth.getSession().then(({ data }) => {
      if (!active) return;
      apply(data.session);
    });

    const { data: sub } = supabase.auth.onAuthStateChange((_event, next) =>
      apply(next),
    );

    return () => {
      active = false;
      sub.subscription.unsubscribe();
    };
  }, []);

  const value = useMemo<AuthValue>(
    () => ({
      session,
      user: session?.user ?? null,
      loading,
      signOut: async () => {
        await supabase?.auth.signOut();
      },
    }),
    [session, loading],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
