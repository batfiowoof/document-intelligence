"use client";

import { use, useState } from "react";
import { useTranslations } from "next-intl";
import { UserPlus } from "lucide-react";
import { acceptInvite } from "@/app/lib/api";
import { useOrgStore } from "@/app/lib/stores/orgStore";
import { useAuth } from "@/app/components/AuthProvider";
import { Button } from "@/app/components/ui/Button";
import { isSupabaseConfigured } from "@/app/lib/supabase";

/**
 * Token-based invite acceptance. Gated by AuthGate (the user signs in first when
 * auth is required), so when this renders the caller is authenticated; accepting
 * adds the membership server-side, then we switch the active org and hard-navigate
 * home so every store re-bootstraps under the new org. `params` is a Promise in
 * this Next version — unwrapped with React `use()`.
 */
export default function InviteAcceptPage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = use(params);
  const t = useTranslations("invite");
  const { user } = useAuth();
  const setActiveOrg = useOrgStore((s) => s.setActiveOrg);

  const [status, setStatus] = useState<"idle" | "joining" | "done" | "error">(
    "idle",
  );
  const [orgName, setOrgName] = useState("");

  // Hard navigation home so every store re-bootstraps under the (newly) active org.
  const goHome = () => window.location.assign("/");

  // When auth is on but the user isn't signed in yet (AuthGate normally prevents
  // this), point them at the login screen.
  if (isSupabaseConfigured && !user) {
    return (
      <Card title={t("title")}>
        <p className="text-sm text-muted-foreground">{t("signInFirst")}</p>
        <Button onClick={goHome} className="mt-4">
          {t("goToSignIn")}
        </Button>
      </Card>
    );
  }

  async function onAccept() {
    setStatus("joining");
    try {
      const res = await acceptInvite(token);
      setOrgName(res.name);
      setActiveOrg(res.org_id);
      setStatus("done");
    } catch {
      setStatus("error");
    }
  }

  return (
    <Card title={t("title")}>
      {status === "done" ? (
        <>
          <p className="text-sm text-foreground">{t("success", { name: orgName })}</p>
          <Button onClick={goHome} className="mt-4">
            {t("goToApp")}
          </Button>
        </>
      ) : status === "error" ? (
        <>
          <p className="text-sm text-danger">{t("error")}</p>
          <Button variant="secondary" onClick={goHome} className="mt-4">
            {t("goToApp")}
          </Button>
        </>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">{t("subtitle")}</p>
          <Button
            onClick={onAccept}
            loading={status === "joining"}
            className="mt-4"
          >
            <UserPlus className="h-4 w-4" aria-hidden />
            {status === "joining" ? t("accepting") : t("accept")}
          </Button>
        </>
      )}
    </Card>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-background p-4">
      <div className="w-full max-w-sm rounded-2xl border border-border bg-surface p-6 shadow-sm">
        <h1 className="mb-3 text-lg font-semibold text-foreground">{title}</h1>
        {children}
      </div>
    </div>
  );
}
