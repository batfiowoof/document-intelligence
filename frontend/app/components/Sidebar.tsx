"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  Loader2,
  LogOut,
  MessageSquarePlus,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { listDocuments, uploadDocument, type DocumentItem } from "@/app/lib/api";
import { ThemeToggle } from "@/app/components/ThemeToggle";
import { useAuth } from "@/app/components/AuthProvider";
import { Skeleton } from "@/app/components/ui/Skeleton";
import { useToast } from "@/app/components/ui/Toast";
import { cn } from "@/app/components/ui/cn";

export interface ConversationSummary {
  id: string;
  title: string;
}

interface SidebarProps {
  conversations: ConversationSummary[];
  activeConversationId: string;
  onNewConversation: () => void;
  onSelectConversation: (id: string) => void;
  onDeleteConversation: (id: string) => void;
  onOpenDocument: (id: string) => void;
  activeDocumentId?: string;
}

const ACCEPT = ".pdf,.docx,.txt";
const ALLOWED_EXT = ["pdf", "docx", "txt"];
const MAX_BYTES = 25 * 1024 * 1024; // 25 MB

function StatusLine({ doc }: { doc: DocumentItem }) {
  if (doc.status === "ready") {
    return (
      <span className="flex items-center gap-1 text-xs text-success">
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden />
        Ready{doc.page_count ? ` · ${doc.page_count}p` : ""}
      </span>
    );
  }
  if (doc.status === "failed") {
    return (
      <span className="flex items-center gap-1 text-xs text-danger">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="truncate">{doc.error ? doc.error : "Failed"}</span>
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1 text-xs text-warning">
      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
      {doc.status === "processing" ? "Processing…" : "Pending…"}
    </span>
  );
}

export function Sidebar({
  conversations,
  activeConversationId,
  onNewConversation,
  onSelectConversation,
  onDeleteConversation,
  onOpenDocument,
  activeDocumentId,
}: SidebarProps) {
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();
  const { user, signOut } = useAuth();

  async function refresh() {
    try {
      setDocs(await listDocuments());
    } catch {
      /* backend not up yet — list refresh is best-effort */
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial + polled document fetch
    refresh();
    const t = setInterval(refresh, 2500);
    return () => clearInterval(t);
  }, []);

  async function upload(file: File) {
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (!ALLOWED_EXT.includes(ext)) {
      toast({
        message: `Unsupported file type ".${ext}". Use PDF, DOCX, or TXT.`,
        variant: "error",
      });
      return;
    }
    if (file.size > MAX_BYTES) {
      toast({
        message: `"${file.name}" is too large (max 25 MB).`,
        variant: "error",
      });
      return;
    }
    setUploading(true);
    try {
      await uploadDocument(file);
      toast({ message: `Uploading "${file.name}"…`, variant: "success" });
      await refresh();
    } catch {
      toast({
        message: `Upload failed for "${file.name}". Is the backend running?`,
        variant: "error",
      });
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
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

  function confirmDelete(id: string) {
    toast({
      message: "Delete this conversation?",
      action: { label: "Delete", onClick: () => onDeleteConversation(id) },
    });
  }

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <h1 className="text-sm font-semibold text-foreground">
          Document Intelligence
        </h1>
        <ThemeToggle />
      </div>

      {/* Conversations */}
      <section className="flex min-h-0 flex-1 flex-col border-b border-border">
        <div className="flex items-center justify-between gap-2 px-3 pb-1 pt-3">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Chats
          </h2>
          <button
            type="button"
            onClick={onNewConversation}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden />
            New chat
          </button>
        </div>
        <ul className="flex-1 space-y-0.5 overflow-auto p-2 pt-1">
          {conversations.map((c) => {
            const isActive = c.id === activeConversationId;
            return (
              <li key={c.id} className="group relative">
                <button
                  type="button"
                  onClick={() => onSelectConversation(c.id)}
                  aria-current={isActive ? "true" : undefined}
                  className={cn(
                    "flex w-full items-center rounded-lg py-2 pl-2 pr-8 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                    isActive
                      ? "bg-surface-muted text-foreground"
                      : "text-muted-foreground hover:bg-surface-muted hover:text-foreground",
                  )}
                >
                  <span className="truncate">{c.title}</span>
                </button>
                <button
                  type="button"
                  onClick={() => confirmDelete(c.id)}
                  aria-label={`Delete conversation: ${c.title}`}
                  title="Delete conversation"
                  className="absolute right-1 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-muted-foreground opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent group-hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      {/* Documents */}
      <section className="flex min-h-0 flex-1 flex-col">
        <div className="px-3 pb-2 pt-3">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Documents
          </h2>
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
              {uploading ? "Uploading…" : "Upload a document"}
            </span>
            <span className="text-xs text-muted-foreground">
              Drop or click · PDF, DOCX, TXT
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
          ) : docs.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
              <FileText className="h-6 w-6 text-muted-foreground" aria-hidden />
              <p className="text-sm font-medium text-foreground">
                No documents yet
              </p>
              <p className="text-xs text-muted-foreground">
                Upload a PDF, DOCX, or TXT file to start asking questions.
              </p>
            </div>
          ) : (
            <ul className="space-y-0.5">
              {docs.map((d) => {
                const ready = d.status === "ready";
                const isActive = d.id === activeDocumentId;
                return (
                  <li key={d.id}>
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
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>

      {/* Account — only when signed in (auth enabled). */}
      {user && (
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
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
