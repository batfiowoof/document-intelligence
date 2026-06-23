/**
 * Export a single chat answer (question + answer + its citations) to Markdown,
 * and the small browser plumbing to download / copy / share it.
 *
 * Numbering is load-bearing: the raw `Citation.marker` is a retrieval rank and
 * does NOT match the chips the user sees. We run the answer through the same
 * `planCitations()` the UI uses, rewrite each rendered `[n]` to its resolved
 * display number, and drop markers the UI hides — so the exported references line
 * up exactly with the on-screen answer. The `[n]` marker protocol is untouched.
 */
import type { Citation } from "@/app/lib/api";
import { planCitations } from "@/app/lib/citations";

export interface ExportPayload {
  question: string;
  answer: string;
  citations: Citation[];
}

/**
 * Render the answer + a `## Sources` list to Markdown. The answer body keeps the
 * model's inline `**bold**`/`*italic*`/`` `code` `` (already valid Markdown) and
 * its `[n]` markers are rewritten to the displayed numbers; hidden markers are
 * dropped. Each unique source (by display number) is listed once with its
 * filename, page, and the cited snippet.
 */
export function buildMarkdown({
  question,
  answer,
  citations,
}: ExportPayload): string {
  const { parts, rendered } = planCitations(answer, citations);

  // Rebuild the answer body, rewriting rendered markers to their display number
  // and dropping ones the UI suppresses (out-of-range / relevance-gated).
  let body = "";
  for (let i = 0; i < parts.length; i++) {
    if (i % 2 === 0) {
      body += parts[i];
    } else {
      const info = rendered.get(i);
      if (info) body += `[${info.display}]`;
    }
  }

  // Collect unique sources by display number (first appearance wins, matching the
  // academic numbering planCitations assigns).
  const sources = new Map<number, Citation>();
  for (const { citation, display } of rendered.values()) {
    if (!sources.has(display)) sources.set(display, citation);
  }

  const lines: string[] = [];
  if (question.trim()) lines.push(`# ${question.trim()}`, "");
  lines.push(body.trim());

  if (sources.size) {
    lines.push("", "## Sources", "");
    for (const display of [...sources.keys()].sort((a, b) => a - b)) {
      const c = sources.get(display)!;
      // snippet is the 240-char UI preview; fall back to full content (legacy
      // citations may lack a snippet), collapsing newlines so the quote is tidy.
      const quote = (c.snippet?.trim() || c.content?.trim() || "").replace(
        /\s*\n+\s*/g,
        " ",
      );
      lines.push(`**[${display}]** ${c.filename} — p. ${c.page}`);
      if (quote) lines.push(`> ${quote}`);
      lines.push("");
    }
  }

  return `${lines.join("\n").trimEnd()}\n`;
}

/** A safe, readable `.md` filename derived from the question. */
export function exportFilename(question: string): string {
  const slug = question
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48)
    .replace(/-+$/, "");
  return `${slug || "answer"}.md`;
}

/** Trigger a browser download of `md` as a Markdown file. */
export function downloadMarkdown(filename: string, md: string): void {
  const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.endsWith(".md") ? filename : `${filename}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function copyMarkdown(md: string): Promise<void> {
  await navigator.clipboard.writeText(md);
}

/** Whether the Web Share API is available (progressive enhancement). */
export function canShare(): boolean {
  return (
    typeof navigator !== "undefined" && typeof navigator.share === "function"
  );
}

/** Share via the Web Share API when available, else copy to the clipboard. */
export async function shareAnswer(title: string, md: string): Promise<void> {
  if (canShare()) {
    await navigator.share({ title, text: md });
  } else {
    await copyMarkdown(md);
  }
}
