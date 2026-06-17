"""Character-offset-preserving chunker.

Chunks carry char_start/char_end into the document's extracted text and the
page they begin on. These offsets are the source of truth used by the frontend
to scroll to and highlight the cited passage.

For PDFs, each chunk also carries `bbox`: the highlight rectangles (one per text
line the chunk spans) computed from the parser's per-span boxes. The frontend
overlays these on the rendered PDF. docx/txt have no spans, so `bbox` is empty
and those citations fall back to the plain-text highlight.
"""
from __future__ import annotations

import bisect
from typing import Any

from app.ingestion.parser import ParsedDocument, SpanBox

CHUNK_SIZE = 900          # characters
CHUNK_OVERLAP = 150       # characters


_LINE_GAP = 8  # chars of slack to absorb the inter-line "\n" between same-line spans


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
        else:
            if cur is not None:
                rects.append(cur)
            cur = {
                "page": s.page,
                "rect": [x0, y0, x1, y1],
                "cs": s.char_start,
                "ce": s.char_end,
            }
    if cur is not None:
        rects.append(cur)
    return rects


def chunk_document(parsed: ParsedDocument) -> list[dict[str, Any]]:
    text = parsed.text
    n = len(text)
    chunks: list[dict[str, Any]] = []
    ordinal = 0
    start = 0
    step = max(1, CHUNK_SIZE - CHUNK_OVERLAP)

    # Span start offsets for fast range lookup (spans are emitted in order).
    span_starts = [s.char_start for s in parsed.spans]

    while start < n:
        end = min(start + CHUNK_SIZE, n)
        # Prefer to end on a whitespace boundary for cleaner chunks.
        if end < n:
            ws = text.rfind(" ", start + step, end)
            if ws != -1:
                end = ws

        # Store the *stripped* char range so content == text[char_start:char_end]
        # exactly. That 1:1 mapping lets a query-time citation be narrowed to a
        # specific sentence (app/rag/highlight.py) by offsetting within content.
        raw = text[start:end]
        lead = len(raw) - len(raw.lstrip())
        content = raw.strip()
        if content:
            cs = start + lead
            ce = cs + len(content)
            chunks.append(
                {
                    "ordinal": ordinal,
                    "page": parsed.page_for_offset(cs),
                    "char_start": cs,
                    "char_end": ce,
                    "content": content,
                    "bbox": _bbox_for_range(parsed.spans, span_starts, cs, ce),
                }
            )
            ordinal += 1

        if end >= n:
            break
        start = max(end - CHUNK_OVERLAP, start + 1)

    return chunks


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
