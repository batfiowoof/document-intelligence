"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { FileText, Loader2 } from "lucide-react";
import { authRequired, isSupabaseConfigured, supabase } from "@/app/lib/supabase";
import { useAuth } from "@/app/components/AuthProvider";
import { Button } from "@/app/components/ui/Button";

/**
 * Gates the app behind Supabase Auth when `NEXT_PUBLIC_AUTH_REQUIRED=true`.
 *
 * - auth not required (local dev default) → render the app straight through.
 * - required but Supabase not configured → surface the misconfiguration.
 * - required and logged out → show the login screen.
 * - required and logged in → render the app.
 *
 * Mirrors the backend: with auth off the API falls back to DEV_ORG_ID, so no
 * token is needed; with auth on the backend rejects tokenless requests (401).
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const { session, loading } = useAuth();
  const t = useTranslations("auth");

  if (!authRequired) return <>{children}</>;

  if (!isSupabaseConfigured) {
    return (
      <CenteredCard>
        <h1 className="text-base font-semibold text-foreground">
          {t("notConfiguredTitle")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t.rich("notConfiguredBody", {
            code: (chunks) => <code className="font-mono">{chunks}</code>,
          })}
        </p>
      </CenteredCard>
    );
  }

  if (loading) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" aria-hidden />
        <span className="sr-only">{t("loading")}</span>
      </div>
    );
  }

  if (!session) return <LoginScreen />;

  return <>{children}</>;
}

function CenteredCard({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-background p-4">
      <div className="w-full max-w-sm space-y-4 rounded-2xl border border-border bg-surface p-6 shadow-sm">
        {children}
      </div>
    </div>
  );
}

function LoginScreen() {
  const t = useTranslations("auth");
  const tCommon = useTranslations("common");
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!supabase) return;
    setPending(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "signup") {
        const { data, error } = await supabase.auth.signUp({ email, password });
        if (error) throw error;
        // With email confirmations off (local dev) a session is returned
        // immediately; otherwise prompt the user to confirm.
        if (!data.session) {
          setNotice(t("accountCreated"));
          setMode("signin");
        }
      } else {
        const { error } = await supabase.auth.signInWithPassword({
          email,
          password,
        });
        if (error) throw error;
      }
      // On success, AuthProvider's onAuthStateChange swaps in the app.
    } catch (err) {
      setError(err instanceof Error ? err.message : t("authFailed"));
    } finally {
      setPending(false);
    }
  }

  return (
    <CenteredCard>
      <div className="flex flex-col items-center gap-2 text-center">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent/10 text-accent">
          <FileText className="h-5 w-5" aria-hidden />
        </span>
        <h1 className="text-base font-semibold text-foreground">
          {tCommon("appName")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {mode === "signin"
            ? t("signInToWorkspace")
            : t("createWorkspace")}
        </p>
      </div>

      <form onSubmit={onSubmit} className="space-y-3">
        <div className="space-y-1">
          <label htmlFor="email" className="text-sm font-medium text-foreground">
            {t("email")}
          </label>
          <input
            id="email"
            name="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          />
        </div>
        <div className="space-y-1">
          <label
            htmlFor="password"
            className="text-sm font-medium text-foreground"
          >
            {t("password")}
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete={mode === "signin" ? "current-password" : "new-password"}
            required
            minLength={6}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          />
        </div>

        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
        {notice && <p className="text-sm text-success">{notice}</p>}

        <Button type="submit" loading={pending} className="w-full">
          {mode === "signin" ? t("signIn") : t("signUp")}
        </Button>
      </form>

      <p className="text-center text-sm text-muted-foreground">
        {mode === "signin" ? t("noAccount") : t("haveAccount")}
        <button
          type="button"
          onClick={() => {
            setMode(mode === "signin" ? "signup" : "signin");
            setError(null);
            setNotice(null);
          }}
          className="font-medium text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent rounded"
        >
          {mode === "signin" ? t("signUp") : t("signIn")}
        </button>
      </p>
    </CenteredCard>
  );
}
