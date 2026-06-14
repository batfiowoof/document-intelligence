import { createClient, type SupabaseClient } from "@supabase/supabase-js";

/**
 * Browser Supabase client (Phase 2, step 3). Used only for Auth — login/session
 * and reading the access token attached to backend API calls (see api.ts). The
 * app's data still flows through the FastAPI backend, not PostgREST.
 *
 * The client is created only when the public env vars are present, so the app
 * keeps running login-free in local dev where Supabase isn't configured
 * (mirrors the backend `auth_required=false` fallback to DEV_ORG_ID).
 */
const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

export const isSupabaseConfigured = Boolean(url && anonKey);

/** When true, an unauthenticated user is gated to the login screen. */
export const authRequired = process.env.NEXT_PUBLIC_AUTH_REQUIRED === "true";

export const supabase: SupabaseClient | null = isSupabaseConfigured
  ? createClient(url!, anonKey!, {
      auth: { persistSession: true, autoRefreshToken: true },
    })
  : null;

/**
 * Authorization header for a backend request. Resolves the current access token
 * from the Supabase session; returns an empty object when there is no client or
 * no session (dev / logged-out), so callers can always spread it unconditionally.
 */
export async function authHeaders(): Promise<Record<string, string>> {
  if (!supabase) return {};
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}
