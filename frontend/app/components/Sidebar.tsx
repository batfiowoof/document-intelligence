"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  Loader2,
  LogOut,
  MessageSquarePlus,
  Pencil,
  Plus,
  RotateCcw,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import {
  createCollection,
  deleteDocument,
  listCollections,
  listDocuments,
  retryDocument,
  uploadDocument,
  type Collection,
  type DocumentItem,
  type Visibility,
} from "@/app/lib/api";
import { useConversationStore } from "@/app/lib/stores/conversationStore";
import { useUIStore } from "@/app/lib/stores/uiStore";
import { ThemeToggle } from "@/app/components/ThemeToggle";
import { LanguageToggle } from "@/app/components/LanguageToggle";
import { TeamPanel } from "@/app/components/TeamPanel";
import { useAuth } from "@/app/components/AuthProvider";
import { Skeleton } from "@/app/components/ui/Skeleton";
import { useToast } from "@/app/components/ui/Toast";
import { useConfirm } from "@/app/components/ui/ConfirmDialog";
import { cn } from "@/app/components/ui/cn";

const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.csv,.html,.htm,.md,.markdown,.txt";
const ALLOWED_EXT = [
  "pdf",
  "docx",
  "pptx",
  "xlsx",
  "csv",
  "html",
  "htm",
  "md",
  "markdown",
  "txt",
];
const MAX_BYTES = 25 * 1024 * 1024; // 25 MB

function StatusLine({ doc }: { doc: DocumentItem }) {
  const t = useTranslations("sidebar");
  if (doc.status === "ready") {
    return (
      <span className="flex items-center gap-1 text-xs text-success">
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden />
        {doc.page_count
          ? t("status.readyPages", { count: doc.page_count })
          : t("status.ready")}
      </span>
    );
  }
  if (doc.status === "failed") {
    return (
      <span className="flex items-center gap-1 text-xs text-danger">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="truncate">{doc.error ? doc.error : t("status.failed")}</span>
      </span>
    );
  }
  const processing = doc.status === "processing";
  return (
    <span className="block">
      <span className="flex items-center gap-1 text-xs text-warning">
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
        {processing
          ? t("status.processing", { progress: doc.progress })
          : t("status.pending")}
      </span>
      {processing && (
        <span
          className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-surface-muted"
          role="progressbar"
          aria-valuenow={doc.progress}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <span
            className="block h-full rounded-full bg-accent transition-[width] duration-300"
            style={{ width: `${doc.progress}%` }}
          />
        </span>
      )}
    </span>
  );
}

export function Sidebar() {
  // Conversation list + actions from the store. Derive lightweight summaries
  // (id + title), most-recently-updated first, off the raw store array — keyed
  // off `storedConversations` so the sort/map only re-runs when it changes.
  const storedConversations = useConversationStore((s) => s.conversations);
  const activeConversationId = useConversationStore((s) => s.activeId);
  const onNewConversation = useConversationStore((s) => s.newConversation);
  const onSelectConversation = useConversationStore((s) => s.selectConversation);
  const onRenameConversation = useConversationStore((s) => s.renameConversation);
  const onDeleteConversation = useConversationStore((s) => s.deleteConversation);
  const removeDocumentEverywhere = useConversationStore(
    (s) => s.removeDocumentEverywhere,
  );
  const conversations = useMemo(
    () =>
      [...storedConversations]
        .sort((a, b) => b.updatedAt - a.updatedAt)
        .map((c) => ({ id: c.id, title: c.title })),
    [storedConversations],
  );

  // Document selection + collection scope from the UI store.
  const activeDocumentId = useUIStore((s) => s.source?.documentId);
  const activeCollectionId = useUIStore((s) => s.activeCollectionId);
  const onSelectCollection = useUIStore((s) => s.setActiveCollectionId);
  const onOpenDocument = useUIStore((s) => s.openDocument);
  const clearDocument = useUIStore((s) => s.clearDocument);

  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newVisibility, setNewVisibility] = useState<Visibility>("shared");
  const [loaded, setLoaded] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  // Inline conversation rename: which chat is being edited + its draft title.
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  // Guards the rename input's onBlur: removing the focused input from the DOM
  // (on Enter/Escape) fires blur, which would otherwise re-run commit/cancel with
  // the stale closure. Once a session is finished, both handlers no-op.
  const renameDoneRef = useRef(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();
  const confirm = useConfirm();
  const t = useTranslations("sidebar");
  const tCommon = useTranslations("common");
  const { user, signOut } = useAuth();

  // Only show documents in the active collection (null = all documents).
  const visibleDocs = activeCollectionId
    ? docs.filter((d) => d.collection_id === activeCollectionId)
    : docs;

  async function refresh() {
    try {
      setDocs(await listDocuments());
    } catch {
      /* backend not up yet — list refresh is best-effort */
    } finally {
      setLoaded(true);
    }
  }

  async function refreshCollections() {
    try {
      setCollections(await listCollections());
    } catch {
      /* best-effort */
    }
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial + polled document fetch
    refresh();
    refreshCollections();
    const t = setInterval(refresh, 2500);
    return () => clearInterval(t);
  }, []);

  async function submitCollection() {
    const name = newName.trim();
    if (!name) return;
    try {
      const created = await createCollection(name, newVisibility);
      await refreshCollections();
      onSelectCollection(created.id);
      setNewName("");
      setNewVisibility("shared");
      setCreating(false);
    } catch {
      toast({ message: t("toast.createCollectionFailed"), variant: "error" });
    }
  }

  async function upload(file: File) {
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (!ALLOWED_EXT.includes(ext)) {
      toast({
        message: t("toast.unsupportedType", { ext }),
        variant: "error",
      });
      return;
    }
    if (file.size > MAX_BYTES) {
      toast({
        message: t("toast.tooLarge", { name: file.name }),
        variant: "error",
      });
      return;
    }
    setUploading(true);
    try {
      await uploadDocument(file, activeCollectionId);
      toast({ message: t("toast.uploadingFile", { name: file.name }), variant: "success" });
      await refresh();
    } catch {
      toast({
        message: t("toast.uploadFailed", { name: file.name }),
        variant: "error",
      });
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function onRetry(id: string) {
    try {
      await retryDocument(id);
      toast({ message: t("toast.reingesting"), variant: "success" });
      await refresh();
    } catch {
      toast({ message: t("toast.retryFailed"), variant: "error" });
    }
  }

  async function onDelete(doc: DocumentItem) {
    const ok = await confirm({
      title: t("confirmDeleteDocumentTitle"),
      message: t("confirmDeleteDocumentBody", { name: doc.filename }),
      confirmLabel: t("toast.delete"),
      cancelLabel: t("cancel"),
      variant: "danger",
    });
    if (!ok) return;
    try {
      await deleteDocument(doc.id);
      clearDocument(doc.id); // drop it from the viewer if it's open
      removeDocumentEverywhere(doc.id); // prune from every chat's scope
      await refresh();
    } catch {
      toast({ message: t("toast.deleteDocumentFailed"), variant: "error" });
    }
  }

  function onInputChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) upload(file);
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) upload(file);
  }

  function startRename(id: string, currentTitle: string) {
    renameDoneRef.current = false;
    setRenamingId(id);
    setRenameValue(currentTitle);
  }

  function commitRename() {
    if (renameDoneRef.current) return; // already finished (blur after Enter)
    renameDoneRef.current = true;
    if (renamingId) {
      const next = renameValue.trim();
      // Empty input is treated as cancel — the hook ignores blank titles anyway.
      if (next) onRenameConversation(renamingId, next);
    }
    setRenamingId(null);
    setRenameValue("");
  }

  function cancelRename() {
    if (renameDoneRef.current) return; // suppress the imminent unmount blur
    renameDoneRef.current = true;
    setRenamingId(null);
    setRenameValue("");
  }

  async function confirmDelete(id: string) {
    const ok = await confirm({
      title: t("confirmDeleteConversationTitle"),
      message: t("confirmDeleteConversationBody"),
      confirmLabel: t("toast.delete"),
      cancelLabel: t("cancel"),
      variant: "danger",
    });
    if (ok) onDeleteConversation(id);
  }

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <h1 className="text-sm font-semibold text-foreground">
          {tCommon("appName")}
        </h1>
        <div className="flex items-center gap-1">
          <LanguageToggle />
          <ThemeToggle />
        </div>
      </div>

      {/* Conversations */}
      <section className="flex min-h-0 flex-1 flex-col border-b border-border">
        <div className="flex items-center justify-between gap-2 px-3 pb-1 pt-3">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {t("chats")}
          </h2>
          <button
            type="button"
            onClick={onNewConversation}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden />
            {t("newChat")}
          </button>
        </div>
        <ul className="flex-1 space-y-0.5 overflow-auto p-2 pt-1">
          {conversations.map((c) => {
            const isActive = c.id === activeConversationId;
            if (renamingId === c.id) {
              return (
                <li key={c.id}>
                  <input
                    autoFocus
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onBlur={commitRename}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") commitRename();
                      if (e.key === "Escape") cancelRename();
                    }}
                    aria-label={t("conversationTitleLabel")}
                    className="w-full rounded-lg border border-accent bg-background px-2 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  />
                </li>
              );
            }
            return (
              <li key={c.id} className="group relative">
                <button
                  type="button"
                  onClick={() => onSelectConversation(c.id)}
                  onDoubleClick={() => startRename(c.id, c.title)}
                  aria-current={isActive ? "true" : undefined}
                  className={cn(
                    "flex w-full items-center rounded-lg py-2 pl-2 pr-14 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                    isActive
                      ? "bg-surface-muted text-foreground"
                      : "text-muted-foreground hover:bg-surface-muted hover:text-foreground",
                  )}
                >
                  <span className="truncate">{c.title}</span>
                </button>
                <div className="absolute right-1 top-1/2 flex -translate-y-1/2 items-center gap-0.5">
                  <button
                    type="button"
                    onClick={() => startRename(c.id, c.title)}
                    aria-label={t("renameConversationAria", { title: c.title })}
                    title={t("renameConversation")}
                    className="rounded-md p-1.5 text-muted-foreground opacity-0 transition-opacity hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent group-hover:opacity-100"
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden />
                  </button>
                  <button
                    type="button"
                    onClick={() => confirmDelete(c.id)}
                    aria-label={t("deleteConversationAria", { title: c.title })}
                    title={t("deleteConversation")}
                    className="rounded-md p-1.5 text-muted-foreground opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      {/* Documents */}
      <section className="flex min-h-0 flex-1 flex-col">
        <div className="px-3 pb-2 pt-3">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {t("documents")}
          </h2>

          {/* Collection selector — scopes uploads, the list, and queries. */}
          {creating ? (
            <div className="mb-2 space-y-1.5">
              <div className="flex items-center gap-1.5">
                <input
                  autoFocus
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") submitCollection();
                    if (e.key === "Escape") {
                      setCreating(false);
                      setNewName("");
                    }
                  }}
                  placeholder={t("collectionName")}
                  className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                />
                <button
                  type="button"
                  onClick={submitCollection}
                  className="shrink-0 rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                >
                  {t("add")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreating(false);
                    setNewName("");
                  }}
                  aria-label={t("cancelNewCollection")}
                  className="shrink-0 rounded-md p-1 text-muted-foreground hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
                </button>
              </div>
              {/* Shared = visible to the whole org; Private = only the creator. */}
              <div
                role="radiogroup"
                aria-label={t("collectionVisibilityAria")}
                className="flex items-center gap-1"
              >
                {(["shared", "private"] as Visibility[]).map((v) => (
                  <button
                    key={v}
                    type="button"
                    role="radio"
                    aria-checked={newVisibility === v}
                    onClick={() => setNewVisibility(v)}
                    className={cn(
                      "rounded-md px-2 py-0.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                      newVisibility === v
                        ? "bg-accent text-accent-foreground"
                        : "text-muted-foreground hover:bg-surface-muted",
                    )}
                  >
                    {v === "shared"
                      ? t("newCollectionShared")
                      : t("newCollectionPrivate")}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mb-2 flex items-center gap-1.5">
              <select
                value={activeCollectionId ?? ""}
                onChange={(e) => onSelectCollection(e.target.value || null)}
                aria-label={t("activeCollection")}
                className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
              >
                <option value="">{t("allDocuments")}</option>
                {collections.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => setCreating(true)}
                aria-label={t("newCollection")}
                title={t("newCollection")}
                className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
              >
                <Plus className="h-4 w-4" aria-hidden />
              </button>
            </div>
          )}

          <input
            ref={fileRef}
            type="file"
            accept={ACCEPT}
            onChange={onInputChange}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            disabled={uploading}
            className={cn(
              "flex w-full flex-col items-center gap-1.5 rounded-xl border border-dashed px-3 py-4 text-sm transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-surface",
              "disabled:cursor-not-allowed disabled:opacity-60",
              dragging
                ? "border-accent bg-accent/5 text-accent"
                : "border-border text-muted-foreground hover:border-accent hover:text-foreground",
            )}
          >
            {uploading ? (
              <Loader2 className="h-5 w-5 animate-spin" aria-hidden />
            ) : (
              <UploadCloud className="h-5 w-5" aria-hidden />
            )}
            <span className="font-medium">
              {uploading ? t("uploading") : t("uploadDocument")}
            </span>
            <span className="text-xs text-muted-foreground">
              {t("dropOrClick")}
            </span>
          </button>
        </div>

        <div className="flex-1 overflow-auto px-2 pb-2">
          {!loaded ? (
            <div className="space-y-2 p-1">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : visibleDocs.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
              <FileText className="h-6 w-6 text-muted-foreground" aria-hidden />
              <p className="text-sm font-medium text-foreground">
                {activeCollectionId ? t("noDocumentsHere") : t("noDocumentsYet")}
              </p>
              <p className="text-xs text-muted-foreground">
                {activeCollectionId
                  ? t("noDocumentsHereDesc")
                  : t("noDocumentsYetDesc")}
              </p>
            </div>
          ) : (
            <ul className="space-y-0.5">
              {visibleDocs.map((d) => {
                const ready = d.status === "ready";
                const isActive = d.id === activeDocumentId;
                return (
                  <li key={d.id} className="group relative">
                    <button
                      type="button"
                      onClick={() => ready && onOpenDocument(d.id)}
                      disabled={!ready}
                      aria-current={isActive ? "true" : undefined}
                      className={cn(
                        "w-full rounded-lg px-2 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                        ready ? "cursor-pointer" : "cursor-default",
                        isActive
                          ? "bg-surface-muted"
                          : ready
                            ? "hover:bg-surface-muted"
                            : "",
                      )}
                    >
                      <p className="flex items-center gap-1.5 truncate text-sm text-foreground">
                        <FileText
                          className="h-3.5 w-3.5 shrink-0 text-muted-foreground"
                          aria-hidden
                        />
                        <span className="truncate">{d.filename}</span>
                      </p>
                      <div className="mt-0.5 pl-5">
                        <StatusLine doc={d} />
                      </div>
                    </button>
                    <div className="absolute right-1 top-1.5 flex items-center gap-0.5">
                      {d.status === "failed" && (
                        <button
                          type="button"
                          onClick={() => onRetry(d.id)}
                          aria-label={t("retryIngestionAria", { filename: d.filename })}
                          title={t("retryIngestion")}
                          className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                          {t("retry")}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => onDelete(d)}
                        aria-label={t("deleteDocumentAria", { filename: d.filename })}
                        title={t("deleteDocument")}
                        className="rounded-md p-1.5 text-muted-foreground opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>

      {/* Account — only when signed in (auth enabled). */}
      {user && (
        <div className="border-t border-border">
          {/* Org switcher + team management. */}
          <div className="px-3 py-2">
            <TeamPanel />
          </div>
          <div className="flex items-center gap-2 border-t border-border px-3 py-2">
            <span
              className="min-w-0 flex-1 truncate text-xs text-muted-foreground"
              title={user.email ?? undefined}
            >
              {user.email}
            </span>
            <button
              type="button"
              onClick={() => signOut()}
              className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-surface-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden />
              {t("signOut")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
