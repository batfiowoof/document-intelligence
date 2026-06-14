import { authHeaders } from "./supabase";

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface DocumentItem {
  id: string;
  collection_id: string | null;
  filename: string;
  status: "pending" | "processing" | "ready" | "failed";
  page_count: number | null;
  error: string | null;
  created_at: string;
}

export interface DocumentDetail extends DocumentItem {
  extracted_text: string | null;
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

export async function uploadDocument(file: File): Promise<DocumentItem> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_URL}/documents`, {
    method: "POST",
    // No explicit Content-Type: the browser sets the multipart boundary itself.
    headers: { ...(await authHeaders()) },
    body: form,
  });
  if (!res.ok) throw new Error("Upload failed");
  return res.json();
}

interface StreamHandlers {
  onCitations: (citations: Citation[]) => void;
  onToken: (delta: string) => void;
  onDone: () => void;
}

/**
 * POST /query and consume the SSE stream. Native EventSource only supports GET,
 * so we read the response body and parse `event:`/`data:` frames by hand.
 */
export async function streamQuery(
  question: string,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
    body: JSON.stringify({ question }),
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
      else if (event === "done") handlers.onDone();
    }
  }
}
