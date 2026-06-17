"use client";

import { useTransition } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { Languages } from "lucide-react";
import { IconButton } from "@/app/components/ui/IconButton";
import { setLocale } from "@/i18n/actions";
import { type Locale } from "@/i18n/request";

/**
 * Cycles the UI language between English and Bulgarian. Writes the choice to a
 * cookie via a server action, then refreshes so Server Components re-render with
 * the new locale (mirrors how ThemeToggle persists the theme).
 */
export function LanguageToggle() {
  const locale = useLocale() as Locale;
  const t = useTranslations("language");
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  const next: Locale = locale === "en" ? "bg" : "en";

  function toggle() {
    startTransition(async () => {
      await setLocale(next);
      router.refresh();
    });
  }

  return (
    <IconButton
      label={t("label", { current: t(locale), next: t(next) })}
      onClick={toggle}
      disabled={pending}
    >
      <span className="relative">
        <Languages className="h-5 w-5" aria-hidden />
        <span className="absolute -bottom-1.5 -right-1.5 text-[9px] font-bold uppercase leading-none text-muted-foreground">
          {locale}
        </span>
      </span>
    </IconButton>
  );
}
