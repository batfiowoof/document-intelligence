"""Character-offset-preserving chunker.

Two strategies, selected by `settings.chunk_strategy`:

  flat          `chunk_document` — one window sequence over the whole document.
  hierarchical  `chunk_hierarchical` — the same windowing run once per section,
                so a chunk can never span a heading, plus a `section_index` and a
                breadcrumb-prefixed `embed_text`.

Chunks carry char_start/char_end into the document's extracted text and the
page they begin on. These offsets are the source of truth used by the frontend
to scroll to and highlight the cited passage. **Both strategies keep
`content == text[char_start:char_end]` byte-exact** — the hierarchy is added
around chunks, never by rewriting their text.

For PDFs, each chunk also carries `bbox`: the highlight rectangles (one per text
line the chunk spans) computed from the parser's per-span boxes. The frontend
overlays these on the rendered PDF. docx/txt have no spans, so `bbox` is empty
and those citations fall back to the plain-text highlight.
"""
from __future__ import annotations

import bisect
from typing import Any

from app.core.config import settings
from app.ingestion.parser import ParsedDocument, SpanBox

# Flat-strategy sizes. The hierarchical strategy uses the (smaller)
# `settings.chunk_size` / `chunk_overlap` instead: a section already bounds the
# topic, so a smaller child gives a sharper vector, and the context the LLM needs
# is restored at query time by expanding to the section (app/rag/expand.py).
CHUNK_SIZE = 900          # characters
CHUNK_OVERLAP = 150       # characters


_LINE_GAP = 8  # chars of slack to absorb the inter-line "\n" between same-line spans


def _best_break(text: str, lo: int, hi: int) -> int | None:
    """Latest "natural" break offset within [lo, hi), or None if none exists.

    Tries strongest-first so a chunk ends on the cleanest boundary available in
    its window: paragraph (blank line) > line (also captures bullets/headings,
    each its own line) > sentence end > any whitespace. Returns the index *after*
    the boundary char (so `text[start:end]` ends cleanly and the next chunk can
    begin at a fresh unit). None means "no boundary here" — caller keeps the
    hard window end.
    """
    if hi <= lo:
        return None
    window = text[lo:hi]
    # Paragraph break: end right after the blank line.
    p = window.rfind("\n\n")
    if p != -1:
        return lo + p + 2
    # Line break (bullets/headings are their own lines): end right after it.
    nl = window.rfind("\n")
    if nl != -1:
        return lo + nl + 1
    # Sentence end: latest ".!?" followed by a space, end right after the punct.
    for i in range(len(window) - 1, -1, -1):
        if window[i] in ".!?" and i + 1 < len(window) and window[i + 1] == " ":
            return lo + i + 1
    # Fall back to the latest single space.
    ws = window.rfind(" ")
    if ws != -1:
        return lo + ws
    return None


def _next_start(text: str, raw_start: int, floor: int, limit: int) -> int:
    """Snap an overlap start to a clean word/line boundary in [floor, limit).

    `raw_start` (= end - CHUNK_OVERLAP) usually lands mid-word; snapping it to a
    boundary is what keeps a chunk from beginning "ucation…". The result always
    satisfies the load-bearing invariant `start == 0 or text[start-1].isspace()`
    for any text whose tokens are shorter than the overlap window (i.e. all real
    documents):
      1. forward to the next line break (start of the next bullet/paragraph), else
      2. forward to the next space, else
      3. backward to the previous whitespace (more overlap, still clean), else
      4. give up and return `raw_start` (only for a >overlap-long unbreakable run).
    `floor` (= prev chunk start + 1) guarantees forward progress; `limit` (= chunk
    end) keeps the overlap non-empty.
    """
    raw_start = max(raw_start, floor)
    nl = text.find("\n", raw_start, limit)
    if nl != -1 and nl + 1 < limit:
        return nl + 1
    ws = text.find(" ", raw_start, limit)
    if ws != -1 and ws + 1 < limit:
        return ws + 1
    # Forward window is whitespace-free; back up to the previous boundary instead.
    back = max(text.rfind("\n", floor, raw_start), text.rfind(" ", floor, raw_start))
    if back != -1 and back + 1 < limit:
        return back + 1
    return raw_start


def _merge_spans_to_rects(spans: list[SpanBox]) -> list[dict[str, Any]]:
    """Group spans into per-line rectangles (union of boxes sharing a line).

    Returns `[{page, rect: [x0, y0, x1, y1], cs, ce}]`. `cs`/`ce` are the char range
    (into extracted_text) the line covers, so a citation narrowed to a sentence can
    keep only the rects that intersect it — and so the sentence-clip interpolation
    (`app/rag/highlight.py`) maps chars to x positions over a *contiguous* line.

    Spans arrive in reading/char order (the parser assigns offsets sequentially and
    `_bbox_for_range` slices that order). A physical line is a maximal run of
    consecutive spans that share a vertical band **and** are char-contiguous. The
    char-contiguity guard is what keeps multi-column layouts honest: a different
    column/region is a separate PyMuPDF block emitted later, so even at the same y
    its first span's `char_start` jumps far past the current line's `ce` and starts
    a fresh rect — instead of fusing two columns into one bogus wide line.
    """
    rects: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for s in spans:
        x0, y0, x1, y1 = s.bbox
        same_line = (
            cur is not None
            and cur["page"] == s.page
            and y0 < cur["rect"][3]
            and y1 > cur["rect"][1]  # vertical overlap with the current line
            and s.char_start <= cur["ce"] + _LINE_GAP  # contiguous in reading order
        )
        if same_line:
            r = cur["rect"]
            r[0], r[1] = min(r[0], x0), min(r[1], y0)
            r[2], r[3] = max(r[2], x1), max(r[3], y1)
            cur["cs"] = min(cur["cs"], s.char_start)
            cur["ce"] = max(cur["ce"], s.char_end)
            if s.is_table:
                cur["table"] = True
        else:
            if cur is not None:
                rects.append(cur)
            cur = {
                "page": s.page,
                "rect": [x0, y0, x1, y1],
                "cs": s.char_start,
                "ce": s.char_end,
            }
            # Only tables carry the flag, so non-table rects stay byte-identical.
            if s.is_table:
                cur["table"] = True
    if cur is not None:
        rects.append(cur)
    return rects


def _respect_atomic(
    start: int, end: int, atomic: list[tuple[int, int]]
) -> tuple[int, bool]:
    """Adjust a tentative chunk `end` so no atomic range is split, plus a flag for
    whether the cut was forced (forced cuts advance without the usual overlap, so a
    table isn't duplicated into the next chunk).

    Two cases per range [a, b): the chunk *starts at/inside* a table → the whole
    table is this chunk (`end = b`, even past CHUNK_SIZE); or a table *starts within*
    this chunk's window → cut just before it (`end = a`) so the table starts fresh.
    No range affected → the tentative `end` is returned unchanged (forced=False),
    so empty `atomic` is exactly the original behaviour.
    """
    for a, b in atomic:
        if a <= start < b:
            return b, True
        if start < a < end:
            return a, True
    return end, False


def _windows(
    text: str,
    lo: int,
    hi: int,
    size: int,
    overlap: int,
    atomic: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Stripped `(char_start, char_end)` ranges tiling `[lo, hi)` with overlap.

    This is the original `chunk_document` loop, generalized from "the whole text"
    to "an arbitrary range" so the hierarchical chunker can run it once per
    section — which is what makes a chunk unable to span a heading, without adding
    a new rule to `_best_break`. With `lo=0, hi=len(text)` the behaviour is
    identical to before.

    Ranges whose content is whitespace-only are dropped (no empty chunks).
    """
    out: list[tuple[int, int]] = []
    step = max(1, size - overlap)
    start = lo
    while start < hi:
        end = min(start + size, hi)
        # Prefer to end on a natural boundary (paragraph > line/bullet > sentence >
        # whitespace) within the window so a bullet/paragraph isn't cut across two
        # chunks. Falls back to the hard window end when the window has no boundary.
        if end < hi:
            brk = _best_break(text, start + step, end)
            if brk is not None:
                end = brk

        # Keep atomic regions (e.g. tables) whole — may push `end` out past
        # `size` (table is its own chunk) or pull it back before a table. An
        # atomic range is allowed to overhang `hi`: keeping a table intact beats
        # respecting a section bound that was detected *inside* one.
        forced = False
        if atomic:
            end, forced = _respect_atomic(start, end, atomic)

        # Store the *stripped* char range so content == text[char_start:char_end]
        # exactly. That 1:1 mapping lets a query-time citation be narrowed to a
        # specific sentence (app/rag/highlight.py) by offsetting within content.
        raw = text[start:end]
        lead = len(raw) - len(raw.lstrip())
        content = raw.strip()
        if content:
            cs = start + lead
            out.append((cs, cs + len(content)))

        if end >= hi:
            break
        # A forced (atomic) cut advances exactly to `end` with no backward overlap,
        # so a table is neither split nor duplicated into the neighbouring chunk.
        # Otherwise advance to the overlap point, snapped to a word/line boundary so
        # the next chunk never begins mid-word. `start + 1` floor guarantees progress.
        start = end if forced else _next_start(text, end - overlap, start + 1, end)
    return out


def chunk_document(parsed: ParsedDocument) -> list[dict[str, Any]]:
    """Flat chunking — one ordered window sequence over the whole document.

    The `CHUNK_STRATEGY=flat` path, kept as-is for comparison against the
    hierarchical strategy and for documents ingested before sections existed.
    """
    text = parsed.text
    # Span start offsets for fast range lookup (spans are emitted in order).
    span_starts = [s.char_start for s in parsed.spans]
    atomic = sorted(parsed.atomic_ranges)

    chunks: list[dict[str, Any]] = []
    for ordinal, (cs, ce) in enumerate(
        _windows(text, 0, len(text), CHUNK_SIZE, CHUNK_OVERLAP, atomic)
    ):
        chunks.append(
            {
                "ordinal": ordinal,
                "page": parsed.page_for_offset(cs),
                "char_start": cs,
                "char_end": ce,
                "content": text[cs:ce],
                "bbox": _bbox_for_range(parsed.spans, span_starts, cs, ce),
            }
        )
    return chunks


def chunk_hierarchical(
    parsed: ParsedDocument,
    sections: list[dict[str, Any]],
    filename: str,
) -> list[dict[str, Any]]:
    """Section-aware chunking: window each leaf section independently.

    Two additions over `chunk_document`, and nothing else changes:

    * ``section_index`` — position into `sections`, resolved to a `section_id` at
      insert time.
    * ``embed_text`` — the breadcrumb-prefixed text that gets **embedded**. The
      stored ``content`` is left byte-identical to ``text[char_start:char_end]``,
      because that identity is what makes a citation resolve to a precise
      highlight (`app/rag/highlight.py`). Prefixing the vector input but not the
      stored text is how a chunk gains "which chapter am I in?" signal without
      any of it leaking into the citation.

    Only *leaf* sections are chunked, plus any body text a parent holds directly
    before its first child — so no text is chunked twice and none is skipped.
    """
    text = parsed.text
    span_starts = [s.char_start for s in parsed.spans]
    atomic = sorted(parsed.atomic_ranges)
    size = max(1, settings.chunk_size)
    overlap = max(0, min(settings.chunk_overlap, size - 1))

    chunks: list[dict[str, Any]] = []
    ordinal = 0
    for index, sec in enumerate(sections):
        for lo, hi in _own_ranges(sections, index):
            for cs, ce in _windows(text, lo, hi, size, overlap, atomic):
                content = text[cs:ce]
                chunks.append(
                    {
                        "ordinal": ordinal,
                        "page": parsed.page_for_offset(cs),
                        "char_start": cs,
                        "char_end": ce,
                        "content": content,
                        "bbox": _bbox_for_range(parsed.spans, span_starts, cs, ce),
                        "section_index": index,
                        "embed_text": _embed_text(filename, sec, content),
                    }
                )
                ordinal += 1
    return chunks


def _own_ranges(
    sections: list[dict[str, Any]], index: int
) -> list[tuple[int, int]]:
    """Char ranges belonging to `sections[index]` but to none of its children.

    A parent chapter usually has a short lead-in paragraph before its first
    subsection. That text belongs to the parent; everything after it belongs to
    the children. Subtracting the children's ranges from the parent's is what
    keeps the union of all sections' own-ranges equal to the document, with no
    text chunked twice.
    """
    sec = sections[index]
    lo, hi = sec["char_start"], sec["char_end"]
    if hi <= lo:
        return []
    child_spans = sorted(
        (c["char_start"], c["char_end"])
        for c in sections
        if c["parent_index"] == index
    )
    out: list[tuple[int, int]] = []
    cursor = lo
    for c_lo, c_hi in child_spans:
        if c_lo > cursor:
            out.append((cursor, min(c_lo, hi)))
        cursor = max(cursor, c_hi)
        if cursor >= hi:
            break
    if cursor < hi:
        out.append((cursor, hi))
    return [(a, b) for a, b in out if b > a]


def _embed_text(filename: str, section: dict[str, Any], content: str) -> str:
    """What actually gets embedded: breadcrumb + content, or content alone.

    This is the cheap, deterministic stand-in for Anthropic's Contextual
    Retrieval — it costs zero LLM calls and fixes the same core failure, a chunk
    reading "up to 12 weeks" with no vector signal about *what* is 12 weeks.
    `section["path"]` already starts with the filename (the root section's title),
    so it is not repeated here.
    """
    if not settings.embed_breadcrumb:
        return content
    path = section.get("path") or filename
    return f"{path}\n\n{content}"


def _bbox_for_range(
    spans: list[SpanBox],
    span_starts: list[int],
    start: int,
    end: int,
) -> list[dict[str, Any]]:
    """Highlight rects for the chunk's char range, or [] when there are no spans."""
    if not spans:
        return []
    # First span that could overlap: its char_end > start. span_starts is sorted;
    # back up one from the insertion point since a span starting before `start`
    # may still extend into the range.
    i = max(0, bisect.bisect_left(span_starts, start) - 1)
    overlapping: list[SpanBox] = []
    for s in spans[i:]:
        if s.char_start >= end:
            break
        if s.char_end > start:
            overlapping.append(s)
    return _merge_spans_to_rects(overlapping)
