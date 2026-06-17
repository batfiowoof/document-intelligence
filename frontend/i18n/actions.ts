"use server";

import { cookies } from "next/headers";
import { DEFAULT_LOCALE, LOCALE_COOKIE, LOCALES, type Locale } from "./request";

// Persist the chosen UI language in a cookie that `getRequestConfig` reads on the
// next render. The LanguageToggle calls `router.refresh()` afterwards so Server
// Components re-render with the new locale (no URL change, no full reload).
export async function setLocale(locale: Locale) {
  if (!(LOCALES as readonly string[]).includes(locale)) {
    locale = DEFAULT_LOCALE;
  }
  const store = await cookies();
  store.set(LOCALE_COOKIE, locale, {
    path: "/",
    maxAge: 60 * 60 * 24 * 365, // 1 year
    sameSite: "lax",
  });
}
