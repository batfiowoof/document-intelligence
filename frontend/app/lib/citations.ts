/**
 * Pure citation-resolution logic for the streamed answer — extracted from
 * `Chat.tsx` so it can be unit-tested without React/Next (vitest, node env).
 *
 * The model only emits inline `[n]` markers; everything here decides, at render
 * time, which chip a marker actually points at and what number it shows. It does
 * NOT touch the marker protocol. See `ROADMAP.md` § "Post-launch findings".
 */
import type { Citation } from "@/app/lib/api";

/** English stopwords (mirrors backend `app/rag/highlight.py`) — stripped before
 * the citation-relevance overlap check below. */
export const STOPWORDS = new Set(
  "a an and are as at be by for from has have how in is it its of on or that the this to was were what when where which who why will with you your".split(
    " ",
  ),
);

/** Significant lowercased word tokens. Unicode-aware (`\p{L}`) so Bulgarian text
 * tokenizes too, not just ASCII. Null-safe: legacy citations persisted before the
 * `content` field existed have `content === undefined`, so callers may pass
 * undefined — that yields an empty set (zero overlap) instead of throwing. */
export function keywords(text: string | undefined | null): Set<string> {
  const out = new Set<string>();
  if (!text) return out;
  for (const m of text.toLowerCase().matchAll(/[\p{L}\p{N}]+/gu)) {
    if (!STOPWORDS.has(m[0])) out.add(m[0]);
  }
  return out;
}

export function overlap(a: Set<string>, b: Set<string>): number {
  let n = 0;
  for (const w of a) if (b.has(w)) n++;
  return n;
}

/** A citation chip renders only if its passage shares at least this many keywords
 * with the claim sentence. The local model mislabels which `[n]` supports a claim
 * ~30% of the time; wrong passages overlap ~0 keywords with the claim, correct
 * ones many — so this gate drops most bogus chips while keeping the real ones
 * (measured: precision ~70% → ~86%, ~14% of correct citations lost). */
export const CITATION_MIN_OVERLAP = 2;

/** When the model labels a claim with one `[n]` but the supporting text actually
 * lives in a *different* retrieved chunk (common: the 150-char chunk overlap
 * duplicates a passage across two chunks, and the model points at the tail copy
 * that only holds an orphan fragment), re-route the chip to the chunk whose
 * passage best matches the claim. Only override the model's chunk when another
 * one wins by at least this keyword margin — a near-tie keeps the model's choice
 * so we never send the user somewhere the model didn't point without clear cause. */
export const REROUTE_MARGIN = 3;

/** The answer sentence ending at the marker token `parts[i]` — the prose the
 * model wrote just before `[n]`. Used to re-narrow the highlight to exactly the
 * cited text (a far better signal than the original question). */
export function answerSentenceBefore(parts: string[], i: number): string {
  let prefix = "";
  for (let j = 0; j < i; j++) {
    prefix += j % 2 === 0 ? parts[j] : `[${parts[j]}]`;
  }
  const plain = prefix.replace(/\[\d+\]/g, " ");
  const sentences = plain
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return sentences.length ? sentences[sentences.length - 1] : plain.trim();
}

/** Resolve which retrieved chunk a marker's chip should point at. Defaults to the
 * model-labeled chunk, but re-routes to a clearly-better-overlapping chunk among
 * all retrieved citations (see `REROUTE_MARGIN`). A citation with no `content`
 * (legacy) scores 0, so it never wins and never loses its own marker. */
export function resolveCitation(
  labeled: Citation,
  claim: string,
  citations: Citation[],
): Citation {
  const claimKw = keywords(claim);
  const labeledScore = overlap(claimKw, keywords(labeled.content));
  let best = labeled;
  let bestScore = labeledScore;
  for (const c of citations) {
    if (c === labeled) continue;
    const s = overlap(claimKw, keywords(c.content));
    if (s > bestScore) {
      best = c;
      bestScore = s;
    }
  }
  return bestScore - labeledScore >= REROUTE_MARGIN ? best : labeled;
}

/** What a single rendered marker resolves to: the chunk to highlight, its
 * academic-style display number, and the claim sentence to re-narrow against. */
export interface RenderedCitation {
  citation: Citation;
  display: number;
  claim: string;
}

/** The render plan for an answer: the `[n]`-split `parts` and, keyed by the odd
 * (marker) part index, the citations that should actually render. */
export interface CitationPlan {
  parts: string[];
  rendered: Map<number, RenderedCitation>;
}

/**
 * Decide, for a streamed answer, which `[n]` markers render and as what number.
 *
 * Pipeline per marker: validity (drop out-of-range markers the model invented) →
 * re-route to the chunk that actually supports the claim → relevance-gate (drop a
 * chip whose passage doesn't lexically support the claim) → first-appearance
 * display numbering keyed by resolved chunk → adjacent-duplicate collapse.
 *
 * Legacy citations without `content` bypass the relevance gate: their persisted
 * `char_start/char_end` still highlight on click, so suppressing them would be a
 * pointless regression on old conversations.
 */
export function planCitations(
  text: string,
  citations: Citation[],
): CitationPlan {
  const byMarker = new Map(citations.map((c) => [c.marker, c]));
  // The model often wraps a marker in prose parentheses, e.g. "([1])" or
  // "([2][3])". Strip a paren that wraps *only* citation markers so chips don't
  // render as "(1)"; other parentheses are left untouched.
  const cleaned = text.replace(/\(\s*(\[\d+\](?:\s*\[\d+\])*)\s*\)/g, "$1");
  // Split on [n] markers, keeping the captured number.
  const parts = cleaned.split(/\[(\d+)\]/g);

  // Pre-pass: decide which marker parts actually render and assign incremental,
  // first-appearance display numbers. The raw `marker` is the chunk's retrieval
  // rank, so it comes out repeated / out of order (1, 1, 2, 2, 3); here each
  // distinct source gets the next number in reading order, and a source cited
  // again reuses its number (academic style). Validity + relevance gates run
  // here so only rendered chips consume a number.
  const rendered = new Map<number, RenderedCitation>();
  // Keyed by the *resolved* chunk id (not the raw marker) so two prose markers
  // that re-route to the same chunk collapse to one display number (academic
  // style), and a re-routed chip reuses the number of an earlier chip on its
  // chunk.
  const displayByChunk = new Map<string, number>();
  let counter = 0;
  for (let i = 1; i < parts.length; i += 2) {
    const marker = Number(parts[i]);
    const labeled = byMarker.get(marker);
    // The model occasionally invents an out-of-range marker (e.g. [4] when only
    // 3 passages exist) — it resolves to no citation, so drop it.
    if (!labeled) continue;
    const claim = answerSentenceBefore(parts, i);
    // Re-route the chip to the chunk that actually supports the claim when the
    // model mislabeled it (see resolveCitation), then relevance-gate the result.
    const citation = resolveCitation(labeled, claim, citations);
    // Relevance gate: hide a chip whose passage doesn't lexically support the
    // claim sentence — the local model frequently cites the wrong `[n]`. Skip
    // the gate for legacy citations with no `content` (can't assess → keep it).
    if (
      citation.content != null &&
      overlap(keywords(claim), keywords(citation.content)) < CITATION_MIN_OVERLAP
    )
      continue;
    let display = displayByChunk.get(citation.chunk_id);
    if (display === undefined) {
      display = ++counter;
      displayByChunk.set(citation.chunk_id, display);
    }
    rendered.set(i, { citation, display, claim });
  }

  // Collapse runs of adjacent markers that resolve to the same source. The model
  // often hedges a single claim with two markers (e.g. "[1][3]") that — because
  // the chunk overlap duplicates a passage across chunks — re-route to the same
  // chunk and share a display number. Rendering "[1][1]" is just noise, so when
  // consecutive rendered chips have the same display number and only whitespace
  // separates them in the prose, keep the first and drop the rest.
  const markerIdx: number[] = [];
  for (let i = 1; i < parts.length; i += 2) if (rendered.has(i)) markerIdx.push(i);
  let lastKept = markerIdx[0];
  for (let k = 1; k < markerIdx.length; k++) {
    const cur = markerIdx[k];
    // Visible prose between the last kept chip and this one — even (text) parts
    // only, so a collapsed marker's bare digit doesn't count as separating text.
    let between = "";
    for (let j = lastKept + 1; j < cur; j++) if (j % 2 === 0) between += parts[j];
    if (
      between.trim() === "" &&
      rendered.get(lastKept)!.display === rendered.get(cur)!.display
    ) {
      rendered.delete(cur);
    } else {
      lastKept = cur;
    }
  }

  return { parts, rendered };
}
