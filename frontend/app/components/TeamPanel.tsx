"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { Copy, Trash2, Users, X } from "lucide-react";
import {
  createInvite,
  listInvites,
  listMembers,
  listOrgs,
  removeMember,
  revokeInvite,
  setMemberRole,
  type Invite,
  type Member,
  type Role,
} from "@/app/lib/api";
import { useOrgStore } from "@/app/lib/stores/orgStore";
import { useAuth } from "@/app/components/AuthProvider";
import { Button } from "@/app/components/ui/Button";
import { IconButton } from "@/app/components/ui/IconButton";
import { useToast } from "@/app/components/ui/Toast";
import { useConfirm } from "@/app/components/ui/ConfirmDialog";

const ROLES: Role[] = ["owner", "member", "viewer"];

/** Org switcher + "Manage team" entry point. Lives in the Sidebar account area
 *  (auth-on only). Switching org reloads so every store re-bootstraps under the
 *  new X-Org-Id cleanly. */
export function TeamPanel() {
  const t = useTranslations("team");
  const orgs = useOrgStore((s) => s.orgs);
  const activeOrgId = useOrgStore((s) => s.activeOrgId);
  const setOrgs = useOrgStore((s) => s.setOrgs);
  const setActiveOrg = useOrgStore((s) => s.setActiveOrg);
  const [open, setOpen] = useState(false);

  // Load the caller's orgs once on mount (best-effort).
  useEffect(() => {
    let cancelled = false;
    listOrgs()
      .then((res) => !cancelled && setOrgs(res.orgs, res.active_org_id))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [setOrgs]);

  function switchOrg(id: string) {
    if (id === activeOrgId) return;
    setActiveOrg(id);
    // Reload so conversations/documents/scope re-fetch under the new org.
    window.location.reload();
  }

  const roleLabel = (r: Role) =>
    r === "owner" ? t("roleOwner") : r === "member" ? t("roleMember") : t("roleViewer");

  return (
    <div className="flex items-center gap-1.5">
      {orgs.length > 1 ? (
        <select
          value={activeOrgId ?? ""}
          onChange={(e) => switchOrg(e.target.value)}
          aria-label={t("switchOrgAria")}
          className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        >
          {orgs.map((o) => (
            <option key={o.org_id} value={o.org_id}>
              {o.name} · {roleLabel(o.role)}
            </option>
          ))}
        </select>
      ) : (
        <span className="min-w-0 flex-1" />
      )}
      <IconButton
        label={t("manageTeam")}
        onClick={() => setOpen(true)}
        className="h-7 w-7 shrink-0"
      >
        <Users className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
      </IconButton>

      <AnimatePresence>
        {open && <TeamModal onClose={() => setOpen(false)} />}
      </AnimatePresence>
    </div>
  );
}

function TeamModal({ onClose }: { onClose: () => void }) {
  const t = useTranslations("team");
  const reduceMotion = useReducedMotion();
  const toast = useToast();
  const confirm = useConfirm();
  const { user } = useAuth();
  const role = useOrgStore((s) => s.activeRole());
  const isOwner = role === "owner";

  const [members, setMembers] = useState<Member[] | null>(null);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [email, setEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<Role>("member");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const m = await listMembers();
      setMembers(m);
      if (isOwner) setInvites(await listInvites());
    } catch {
      toast({ message: t("loadError"), variant: "error" });
    }
  }, [isOwner, toast, t]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- async load on open
    load();
  }, [load]);

  // Close on Escape.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const roleLabel = (r: Role) =>
    r === "owner" ? t("roleOwner") : r === "member" ? t("roleMember") : t("roleViewer");

  async function onChangeRole(userId: string, next: Role) {
    try {
      await setMemberRole(userId, next);
      await load();
    } catch {
      toast({ message: t("actionError"), variant: "error" });
    }
  }

  async function onRemove(userId: string) {
    const ok = await confirm({
      title: t("confirmRemoveTitle"),
      message: t("confirmRemoveBody"),
      confirmLabel: t("remove"),
      cancelLabel: t("cancel"),
      variant: "danger",
    });
    if (!ok) return;
    try {
      await removeMember(userId);
      await load();
    } catch {
      toast({ message: t("actionError"), variant: "error" });
    }
  }

  async function onCreateInvite() {
    const addr = email.trim();
    if (!addr || busy) return;
    setBusy(true);
    try {
      await createInvite(addr, inviteRole);
      setEmail("");
      await load();
    } catch {
      toast({ message: t("actionError"), variant: "error" });
    } finally {
      setBusy(false);
    }
  }

  async function onRevoke(id: string) {
    try {
      await revokeInvite(id);
      setInvites((cur) => cur.filter((i) => i.id !== id));
    } catch {
      toast({ message: t("actionError"), variant: "error" });
    }
  }

  function inviteLink(token: string): string {
    const origin =
      typeof window !== "undefined" ? window.location.origin : "";
    return `${origin}/invite/${token}`;
  }

  async function copyLink(token: string) {
    try {
      await navigator.clipboard.writeText(inviteLink(token));
      toast({ message: t("linkCopied"), variant: "success" });
    } catch {
      toast({ message: t("actionError"), variant: "error" });
    }
  }

  return (
    <motion.div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label={t("title")}
        initial={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.98 }}
        transition={{ duration: 0.18, ease: "easeOut" }}
        className="flex max-h-[85vh] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-border bg-surface shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <h2 className="text-sm font-semibold text-foreground">{t("title")}</h2>
          <IconButton label={t("close")} onClick={onClose} className="h-7 w-7">
            <X className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
          </IconButton>
        </div>

        <div className="flex-1 overflow-auto px-4 py-3">
          {/* Members */}
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {t("members")}
          </h3>
          {members === null ? null : members.length === 0 ? (
            <p className="text-xs text-muted-foreground">{t("noMembers")}</p>
          ) : (
            <ul className="space-y-1.5">
              {members.map((m) => {
                const isSelf = m.user_id === user?.id;
                return (
                  <li key={m.user_id} className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate font-mono text-xs text-foreground">
                      {m.user_id.slice(0, 8)}…{isSelf && ` (${t("you")})`}
                    </span>
                    {isOwner ? (
                      <select
                        value={m.role}
                        onChange={(e) => onChangeRole(m.user_id, e.target.value as Role)}
                        aria-label={t("changeRoleAria", { id: m.user_id.slice(0, 8) })}
                        className="rounded-md border border-border bg-background px-1.5 py-1 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {roleLabel(r)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {roleLabel(m.role)}
                      </span>
                    )}
                    {isOwner && !isSelf && (
                      <IconButton
                        label={t("removeMemberAria", { id: m.user_id.slice(0, 8) })}
                        onClick={() => onRemove(m.user_id)}
                        className="h-7 w-7"
                      >
                        <Trash2 className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                      </IconButton>
                    )}
                  </li>
                );
              })}
            </ul>
          )}

          {/* Invites */}
          <h3 className="mb-2 mt-5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {t("invites")}
          </h3>
          {!isOwner ? (
            <p className="text-xs text-muted-foreground">{t("ownerOnly")}</p>
          ) : (
            <>
              <div className="mb-2 flex items-center gap-1.5">
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && onCreateInvite()}
                  placeholder={t("inviteEmailPlaceholder")}
                  aria-label={t("inviteEmailAria")}
                  className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                />
                <select
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value as Role)}
                  aria-label={t("inviteRoleAria")}
                  className="rounded-md border border-border bg-background px-1.5 py-1 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {roleLabel(r)}
                    </option>
                  ))}
                </select>
                <Button size="sm" onClick={onCreateInvite} disabled={!email.trim() || busy}>
                  {t("createInvite")}
                </Button>
              </div>
              {invites.length === 0 ? (
                <p className="text-xs text-muted-foreground">{t("noInvites")}</p>
              ) : (
                <ul className="space-y-1.5">
                  {invites.map((inv) => (
                    <li key={inv.id} className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 truncate text-xs text-foreground">
                        {inv.email}
                        <span className="text-muted-foreground"> · {roleLabel(inv.role)}</span>
                      </span>
                      <IconButton
                        label={t("copyLink")}
                        onClick={() => copyLink(inv.token)}
                        className="h-7 w-7"
                      >
                        <Copy className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                      </IconButton>
                      <IconButton
                        label={t("revokeInviteAria", { email: inv.email })}
                        onClick={() => onRevoke(inv.id)}
                        className="h-7 w-7"
                      >
                        <Trash2 className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
                      </IconButton>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      </motion.div>
    </motion.div>
  );
}
