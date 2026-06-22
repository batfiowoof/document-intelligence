import { authHeaders } from "./supabase";

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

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
}

export async function listDocuments(): Promise<DocumentItem[]> {
  const res = await fetch(`${API_URL}/documents`, {
    cache: "no-store",
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to list documents");
  return res.json();
}

export async function getDocument(id: string): Promise<DocumentDetail> {
  const res = await fetch(`${API_URL}/documents/${id}`, {
    cache: "no-store",
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to load document");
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
    headers: { ...(await authHeaders()) },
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
    headers: { ...(await authHeaders()) },
    body: form,
  });
  if (!res.ok) throw new Error("Upload failed");
  return res.json();
}

/** Delete a document, its chunks, and its stored bytes (server cascades). */
export async function deleteDocument(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/documents/${id}`, {
    method: "DELETE",
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Delete failed");
}

/** Re-ingest a failed document (server reuses the stored bytes). */
export async function retryDocument(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/documents/${id}/retry`, {
    method: "POST",
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Retry failed");
}

export interface Collection {
  id: string;
  name: string;
  created_at: string;
}

export async function listCollections(): Promise<Collection[]> {
  const res = await fetch(`${API_URL}/collections`, {
    cache: "no-store",
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to list collections");
  return res.json();
}

export async function createCollection(name: string): Promise<Collection> {
  const res = await fetch(`${API_URL}/collections`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) throw new Error("Failed to create collection");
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
    headers: { ...(await authHeaders()) },
  });
  if (!res.ok) throw new Error("Failed to list conversations");
  return res.json();
}

export async function getConversation(id: string): Promise<ConversationDetail> {
  const res = await fetch(`${API_URL}/conversations/${id}`, {
    cache: "no-store",
    headers: { ...(await authHeaders()) },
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
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
    body: JSON.stringify({ title }),
  });
  if (!res.ok) throw new Error("Failed to rename conversation");
}

export async function deleteConversation(id: string): Promise<void> {
  const res = await fetch(`${API_URL}/conversations/${id}`, {
    method: "DELETE",
    headers: { ...(await authHeaders()) },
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
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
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
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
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
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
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
