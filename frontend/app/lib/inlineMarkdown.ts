/**
 * Minimal inline-markdown tokenizer for streamed answers.
 *
 * The LLM emits light markdown (`**bold**`, `*italic*`, `` `code` ``); the chat
 * renderer previously printed it verbatim. This splits a text run into emphasis
 * tokens so `Chat.tsx` can render `<strong>`/`<em>`/`<code>` while leaving the
 * `[n]` citation protocol untouched — citation splitting happens first
 * (`planCitations`), and only the plain text *between* markers is tokenized here.
 *
 * Deliberately inline-only (no headings/lists/links): the answer is rendered in a
 * single `whitespace-pre-wrap` paragraph, so newlines and `- ` bullets already
 * show as written, and a full block parser would fight the citation interleaving.
 *
 * Streaming-safe: every construct needs a closing delimiter on the same line, so a
 * half-streamed `**foo` (or a `**bold**` that a `[n]` split in two) just stays
 * literal text until — and unless — it closes.
 */
export interface InlineToken {
  type: "text" | "bold" | "italic" | "code";
  value: string;
}

// Order matters: `**` (bold) is tried before `*` (italic) at each position.
// - bold:   **…**            inner has no `*`/newline
// - code:   `…`              inner has no backtick/newline
// - italic: *…*              inner has no `*`/newline AND no whitespace adjacent
//           to either delimiter, so arithmetic like "3 * 4 * 5" isn't italicized.
const INLINE_RE =
  /\*\*([^*\n]+?)\*\*|`([^`\n]+?)`|\*(?!\s)([^*\n]*?[^*\s]|[^*\s])\*/g;

export function tokenizeInline(text: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  INLINE_RE.lastIndex = 0;
  while ((m = INLINE_RE.exec(text)) !== null) {
    if (m.index > last) {
      tokens.push({ type: "text", value: text.slice(last, m.index) });
    }
    if (m[1] !== undefined) tokens.push({ type: "bold", value: m[1] });
    else if (m[2] !== undefined) tokens.push({ type: "code", value: m[2] });
    else tokens.push({ type: "italic", value: m[3] });
    last = m.index + m[0].length;
  }
  if (last < text.length) {
    tokens.push({ type: "text", value: text.slice(last) });
  }
  return tokens;
}
