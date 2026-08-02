import { authHeaders } from "./supabase";
import { useOrgStore } from "./stores/orgStore";

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** Headers for an authed API call: bearer token + the active org (X-Org-Id), which
 *  lets a multi-org user act in a selected org. The backend verifies membership
 *  before trusting it, so an unknown/forged org id is rejected (403), not honored. */
async function authedHeaders(
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const orgId = useOrgStore.getState().activeOrgId;
  return {
    ...(await authHeaders()),
    ...(orgId ? { "X-Org-Id": orgId } : {}),
    ...extra,
  };
}

export interface DocumentItem {
  id: string;
  collection_id: string | null;
  filename: string;
  status: "pending" | "processing" | "ready" | "failed";
  page_count: number | null;
  progress: number;
  error: string | null;
  created_at: string;
}

/** A highlight rectangle on a PDF page, in PDF points (top-left origin). */
export interface BBoxRect {
  page: number;
  rect: [number, number, number, number]; // x0, y0, x1, y1
}

export interface DocumentDetail extends DocumentItem {
  extracted_text: string | null;
  mime: string | null;
  /** Per-page [width, height] in PDF points; keyed by page number (PDFs only). */
  page_dims: Record<string, [number, number]> | null;
  /** Post-ingest LLM summary; null for docs ingested before the feature or when
   *  SUMMARY_ENABLED is off. */
  summary: string | null;
  /** 3 starter questions the document can answer; null when there's no summary. */
  suggested_questions: string[] | null;
}

export interface Citation {
  marker: number;
  chunk_id: string;
  document_id: string;
  filename: string;
  page: number;
  char_start: number;
  char_end: number;
  score: number;
  snippet: string;
  /** Full chunk text — used client-side to suppress citation chips whose passage
   * doesn't lexically overlap the claim sentence. Optional: citations persisted
   * before this field existed lack it (handled as zero-overlap in citations.ts). */
  content?: string;
  /** Highlight rects over the rendered PDF; null for docx/txt / legacy chunks. */
  bbox: BBoxRect[] | null;
  /** Where this passage sits in the document's chapter tree, e.g.
   *  "Handbook › Benefits › Leave". Null/absent for documents chunked with the
   *  flat strategy and for citations persisted before sections existed — the UI
   *  simply omits the breadcrumb then. Note this describes the chunk, not the
   *  expanded passage the model read: char_start/char_end still bound the exact
   *  cited range, so the highlight is unaffected. */
  section_path?: string | null;
  section_title?: string | null;
  section_id?: string | null;
}

/** One node of a document's outline. `children` nests the chapter tree. */
export interface SectionNode {
  id: string;
  title: string;
  path: string;
  level: number;
  page: number;
  char_start: number;
  char_end: number;
  children: SectionNode[];
}

export async function listDocuments(): Promise<DocumentItem[]> {
  const res = await fetch(`${API_URL}/documents`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list documents");
  return res.json();
}

export async function getDocument(id: string): Promise<DocumentDetail> {
  const res = await fetch(`${API_URL}/documents/${id}`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to load document");
  return res.json();
}

/**
 * The document's chapter tree, already nested. Empty for documents ingested with
 * the flat chunk strategy or before sections existed — callers render no outline
 * in that case rather than treating it as an error.
 */
export async function getDocumentOutline(id: string): Promise<SectionNode[]> {
  const res = await fetch(`${API_URL}/documents/${id}/outline`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to load document outline");
  return res.json();
}

/**
 * Fetch the original document bytes (auth'd) and return an object URL. react-pdf
 * needs the bytes, and the endpoint requires an auth header, so we fetch-to-blob
 * rather than hand react-pdf a bare URL. Caller must revoke the URL when done.
 */
export async function getDocumentFileUrl(id: string): Promise<string> {
  const res = await fetch(`${API_URL}/documents/${id}/file`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to load document file");
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export async function uploadDocument(
  file: File,
  collectionId?: string | null,
): Promise<DocumentItem> {
  const form = new FormData();
  form.append("file", file);
  if (collectionId) form.append("collection_id", collectionId);
  const res = await fetch(`${API_URL}/documents`, {
    method: "POST",
    // No explicit Content-Type: the browser sets the multipart boundary itself.
    headers: await authedHeaders(),
    body: form,
  });
  if (!res.ok) throw new Error("Upload failed");
  return res.json();
}

/** Delete a document, its chunks, and its stored bytes (server cascades). */
export async function deleteDocument(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/documents/${id}`, {
    method: "DELETE",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Delete failed");
}

/** Re-ingest a failed document (server reuses the stored bytes). */
export async function retryDocument(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/documents/${id}/retry`, {
    method: "POST",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Retry failed");
}

export type Visibility = "private" | "shared";

export interface Collection {
  id: string;
  name: string;
  /** Private collections (and their documents) are visible only to their owner. */
  visibility?: Visibility;
  owner_id?: string | null;
  created_at: string;
}

export async function listCollections(): Promise<Collection[]> {
  const res = await fetch(`${API_URL}/collections`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list collections");
  return res.json();
}

export async function createCollection(
  name: string,
  visibility: Visibility = "shared",
): Promise<Collection> {
  const res = await fetch(`${API_URL}/collections`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ name, visibility }),
  });
  if (!res.ok) throw new Error("Failed to create collection");
  return res.json();
}

// ---------- Team management (orgs / members / invites) ----------

export type Role = "owner" | "member" | "viewer";

export interface OrgSummary {
  org_id: string;
  name: string;
  role: Role;
}

export interface Member {
  user_id: string;
  role: Role;
}

export interface Invite {
  id: string;
  email: string;
  role: Role;
  token: string;
  status: string;
  created_at: string;
}

/** The orgs the caller belongs to + the server's view of the active org. */
export async function listOrgs(): Promise<{
  active_org_id: string;
  orgs: OrgSummary[];
}> {
  const res = await fetch(`${API_URL}/orgs`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list organizations");
  return res.json();
}

export async function listMembers(): Promise<Member[]> {
  const res = await fetch(`${API_URL}/members`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list members");
  return res.json();
}

export async function setMemberRole(userId: string, role: Role): Promise<void> {
  const res = await fetch(`${API_URL}/members/${userId}`, {
    method: "PATCH",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ role }),
  });
  if (!res.ok) throw new Error("Failed to change role");
}

export async function removeMember(userId: string): Promise<void> {
  const res = await fetch(`${API_URL}/members/${userId}`, {
    method: "DELETE",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to remove member");
}

export async function listInvites(): Promise<Invite[]> {
  const res = await fetch(`${API_URL}/invites`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list invites");
  return res.json();
}

export async function createInvite(email: string, role: Role): Promise<Invite> {
  const res = await fetch(`${API_URL}/invites`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ email, role }),
  });
  if (!res.ok) throw new Error("Failed to create invite");
  return res.json();
}

export async function revokeInvite(inviteId: string): Promise<void> {
  const res = await fetch(`${API_URL}/invites/${inviteId}`, {
    method: "DELETE",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to revoke invite");
}

/** Accept an invite token; returns the joined org so the client can switch to it. */
export async function acceptInvite(
  token: string,
): Promise<{ org_id: string; name: string; role: Role }> {
  const res = await fetch(`${API_URL}/invites/accept`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ token }),
  });
  if (!res.ok) throw new Error("Invite is invalid or expired");
  return res.json();
}

// ---------- Conversations ----------

/** One persisted message. `citations` is the raw SSE payload; the client
 *  re-applies planCitations() at render, so it round-trips to the same chips. */
export interface ConversationMessage {
  role: "user" | "assistant";
  content: string;
  citations: Citation[] | null;
  ordinal: number;
  /** Persisted 👍/👎 vote: 1 = up, -1 = down, null = no vote. */
  feedback: -1 | 1 | null;
}

/** Sidebar summary (no messages). `document_ids` is the tri-state scope:
 *  null = all docs, [] = must-pick, [ids] = scoped. */
export interface ConversationSummaryDTO {
  id: string;
  title: string;
  document_ids: string[] | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationSummaryDTO {
  messages: ConversationMessage[];
}

export async function listConversations(): Promise<ConversationSummaryDTO[]> {
  const res = await fetch(`${API_URL}/conversations`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to list conversations");
  return res.json();
}

export async function getConversation(id: string): Promise<ConversationDetail> {
  const res = await fetch(`${API_URL}/conversations/${id}`, {
    cache: "no-store",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to load conversation");
  return res.json();
}

export async function renameConversation(
  id: string,
  title: string,
): Promise<void> {
  const res = await fetch(`${API_URL}/conversations/${id}`, {
    method: "PATCH",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ title }),
  });
  if (!res.ok) throw new Error("Failed to rename conversation");
}

export async function deleteConversation(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/conversations/${id}`, {
    method: "DELETE",
    headers: await authedHeaders(),
  });
  if (!res.ok) throw new Error("Failed to delete conversation");
}

/** Record (or clear) a 👍/👎 vote on one assistant answer, keyed by the answer's
 *  per-conversation ordinal. `rating: null` un-votes. Throws on non-2xx so callers
 *  can revert an optimistic UI update. */
export async function setMessageFeedback(
  conversationId: string,
  messageOrdinal: number,
  rating: "up" | "down" | null,
): Promise<void> {
  const res = await fetch(`${API_URL}/conversations/${conversationId}/feedback`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ message_ordinal: messageOrdinal, rating }),
  });
  if (!res.ok) throw new Error("Failed to save feedback");
}

/** Tightened highlight returned by the click-time refine. */
export interface RefinedHighlight {
  char_start: number;
  char_end: number;
  page: number;
  bbox: BBoxRect[] | null;
  /** False when narrowing was a no-op (range is still the whole chunk) — keep
   * the coarse highlight rather than widening back to the block. */
  narrowed: boolean;
}

/**
 * Re-narrow a citation's highlight against the answer sentence at the clicked
 * `[n]` marker (a far better signal than the original question). Returns a
 * tighter range/bbox; callers should fall back to the coarse citation range if
 * this throws.
 */
export async function refineHighlight(
  chunkId: string,
  text: string,
): Promise<RefinedHighlight> {
  const res = await fetch(`${API_URL}/query/highlight`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ chunk_id: chunkId, text }),
  });
  if (!res.ok) throw new Error("Failed to refine highlight");
  return res.json();
}

interface StreamHandlers {
  onCitations: (citations: Citation[]) => void;
  onToken: (delta: string) => void;
  /** `meta.ordinal` is the persisted assistant-turn ordinal (the client keys
   *  answer feedback off it), or null for stateless/legacy clients. */
  onDone: (meta: { ordinal: number | null }) => void;
}

/**
 * POST /query and consume the SSE stream. Native EventSource only supports GET,
 * so we read the response body and parse `event:`/`data:` frames by hand.
 */
/** A prior conversation turn sent for history-aware retrieval + answering. */
export interface HistoryTurn {
  role: "user" | "assistant";
  content: string;
}

export async function streamQuery(
  question: string,
  handlers: StreamHandlers,
  signal?: AbortSignal,
  documentIds?: string[],
  history?: HistoryTurn[],
  conversationId?: string,
): Promise<void> {
  const res = await fetch(`${API_URL}/query`, {
    method: "POST",
    headers: await authedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      question,
      // Scope the query to this chat's documents. Omit entirely for legacy chats
      // (documentIds undefined) so the backend searches all the org's docs.
      ...(documentIds ? { document_ids: documentIds } : {}),
      // Prior turns so the backend can resolve follow-ups (retrieval + answer).
      ...(history && history.length ? { history } : {}),
      // The conversation to persist this turn into (server upserts + appends).
      ...(conversationId ? { conversation_id: conversationId } : {}),
    }),
    signal,
  });
  if (!res.body) throw new Error("No response stream");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    // Normalize CRLF: sse-starlette separates frames with \r\n\r\n.
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      let event = "message";
      const dataLines: string[] = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      const data = dataLines.join("\n");
      if (event === "citations") handlers.onCitations(JSON.parse(data));
      else if (event === "token") handlers.onToken(JSON.parse(data));
      else if (event === "done") {
        const meta = data ? JSON.parse(data) : {};
        handlers.onDone({ ordinal: meta.ordinal ?? null });
      }
    }
  }
}
