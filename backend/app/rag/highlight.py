"""Narrow a citation's highlight from the whole chunk to the most relevant
sentence within it.

Chunks are ~900 chars, so a citation highlight covers a whole block. After
retrieval (and reranking) we pick the chunk sentence with the most lexical
overlap with a *signal* — the question at retrieval time, or, when the user
clicks `[n]`, the answer sentence (a much better fingerprint of the cited text;
see `POST /query/highlight`) — and tighten the citation's `char_start`/`char_end`
(and, for PDFs, the bbox rects + page) to just that sentence.

The highlight unit is a whole **sentence**, never a keyword sub-span (which
collapsed to a single bare word when only one keyword matched) and never the
whole chunk (lists/tables/run-on text with no `.!?` used to fall through to
chunk granularity). When a chunk genuinely can't be segmented we slide a small
word window over it instead — so the highlight is always a coherent, bounded,
readable unit.

This is highlight-only: the chunk's `content` is left whole so the LLM still
sees full context, and the `[n]` marker protocol is unchanged. Lexical overlap
(not embeddings) keeps it cheap and fully local; if nothing overlaps we leave the
citation at chunk granularity (fail-safe).
"""
from __future__ import annotations

import re
from typing import Any

# Segment boundary: a run of text ending at sentence punctuation, OR a newline /
# list-item boundary. Splitting on newlines (not just `.!?`) means lists, tables,
# and headings — which often carry no terminal punctuation — still segment into
# units instead of collapsing to one whole-chunk "sentence". Good enough for
# highlighting; we never need linguistically perfect segmentation.
#
# Caveat this regex alone can't handle: a PDF wraps one logical sentence across
# several physical lines, and the parser emits a `\n` between each (parser.py) —
# so a wrapped sentence would split into per-visual-line fragments and the
# highlight would cover only one line. `_soften_wraps` (PDF path only) rejoins
# those wrap-`\n` into spaces *before* this regex runs, so a wrapped sentence is
# one segment again while real line/list/paragraph boundaries are preserved.
_SENTENCE_RE = re.compile(r"[^.!?\n]*[.!?]+|[^\n]+")
_WORD_RE = re.compile(r"[a-z0-9]+")

# A physical line that *starts a new list item* (so the `\n` before it is a real
# boundary, not a wrap). Common bullet glyphs + ordered-list markers (`1.`, `a)`).
_LIST_ITEM_RE = re.compile(r"[ \t]*(?:[-*•‣◦▪·–—]|\d+[.)]|[A-Za-z][.)])\s")

# Genuinely unsegmentable chunks fall back to a sliding window of this many words.
_WINDOW_WORDS = 30

_STOPWORDS = frozenset(
    """a an and are as at be by for from has have how in is it its of on or that
    the this to was were what when where which who why will with you your""".split()
)


def _keywords(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS}


def _soften_wraps(content: str) -> str:
    """Turn intra-sentence wrap-`\\n` into spaces so a sentence wrapped across PDF
    visual lines segments as one unit (PDF path only — see `_SENTENCE_RE`).

    A single `\\n` is a *soft* wrap (→ space) unless it's a block boundary (part of
    a `\\n\\n`) or the next line starts a new list item — those stay hard so lists,
    paragraphs, and headings keep segmenting. The substitution is 1 char → 1 char,
    so every offset still maps back into the original `content`/`extracted_text`.
    """
    n = len(content)
    out = list(content)
    for i, ch in enumerate(content):
        if ch != "\n":
            continue
        prev = content[i - 1] if i > 0 else "\n"
        nxt = content[i + 1] if i + 1 < n else "\n"
        if prev == "\n" or nxt == "\n":
            continue  # blank-line / block boundary — keep it hard
        if _LIST_ITEM_RE.match(content, i + 1):
            continue  # next line is a new list item — keep the boundary
        out[i] = " "
    return "".join(out)


def _sentences(content: str) -> list[tuple[int, str]]:
    """(offset_within_content, sentence_text) for non-empty sentences/lines."""
    out: list[tuple[int, str]] = []
    for m in _SENTENCE_RE.finditer(content):
        s = m.group()
        if s.strip():
            # Offset of the trimmed sentence within content.
            out.append((m.start() + (len(s) - len(s.lstrip())), s.strip()))
    return out


def _best_window(content: str, q_words: set[str]) -> tuple[int, int] | None:
    """Densest `_WINDOW_WORDS`-word window by distinct keyword matches.

    Fallback for chunks with no sentence/line boundaries, so the highlight is a
    bounded slice rather than the whole ~900-char block. Returns the (start, end)
    char offsets within `content`, or None if no keyword appears at all.
    """
    words = [(m.start(), m.end(), m.group().lower()) for m in _WORD_RE.finditer(content)]
    if not words:
        return None
    best_score = 0
    best_span: tuple[int, int] | None = None
    for i in range(len(words)):
        window = words[i : i + _WINDOW_WORDS]
        score = len({w for _, _, w in window if w in q_words})
        if score > best_score:
            best_score = score
            best_span = (window[0][0], window[-1][1])
    return best_span if best_score else None


def narrow_to_sentence(question: str, chunk: dict[str, Any]) -> None:
    """Tighten `chunk`'s citation range to the most relevant *sentence*.

    Picks the sentence (or list item / line) with the most lexical overlap with
    `question` and highlights the whole of it, so the highlight hugs a coherent
    readable unit — not a bare word, not the whole block. Unsegmentable chunks
    fall back to the densest word window.

    Mutates `chunk` in place: `char_start`, `char_end`, `bbox`, and `page`. No-op
    (leaves chunk granularity) when there's no lexical overlap at all — so a
    citation never narrows to nothing.
    """
    # A table chunk is a single synthetic rect over the whole table; its markdown
    # rows don't map linearly onto that one rect, so narrowing (which x-interpolates
    # a char range across a rect) would carve a meaningless sub-strip. Keep the
    # whole-table highlight instead.
    rects = chunk.get("bbox")
    if rects and any(r.get("table") for r in rects):
        return

    content: str = chunk["content"]
    q_words = _keywords(question)
    if not q_words:
        return

    # PDFs emit a `\n` per visual line, so a wrapped sentence would over-segment.
    # Rejoin wrap-`\n` to spaces (same length → offsets unchanged) for PDF chunks
    # only; text-path chunks (docx/md/csv, empty bbox) keep their logical newlines.
    seg = _soften_wraps(content) if chunk.get("bbox") else content

    sentences = _sentences(seg)
    if len(sentences) <= 1:
        # Single run-on with no boundaries: slide a window instead of highlighting
        # the whole chunk. If even that finds no keyword, leave it whole.
        span = _best_window(seg, q_words)
        if span is None:
            return
        rel_start, rel_end = span
    else:
        best_offset = -1
        best_text = ""
        best_score = 0
        for offset, sent in sentences:
            score = len(_keywords(sent) & q_words)
            if score > best_score:
                best_score = score
                best_offset = offset
                best_text = sent
        if best_score == 0:
            return  # nothing relevant — keep the whole-chunk highlight
        rel_start, rel_end = best_offset, best_offset + len(best_text)

    abs_cs = chunk["char_start"] + rel_start
    abs_ce = chunk["char_start"] + rel_end
    chunk["char_start"] = abs_cs
    chunk["char_end"] = abs_ce

    # Clip the stored (per-line) bbox rects to the narrowed range. Each rect covers
    # chars [cs, ce] across x-range [x0, x1]; map the char overlap to an x sub-range
    # by linear interpolation so the box hugs the cited words, not the whole line
    # (exact for monospace, ~a few px off for proportional fonts). Multi-line
    # phrases left-clip the first line and right-clip the last; middle lines stay.
    rects = chunk.get("bbox")
    if rects:
        clipped: list[dict[str, Any]] = []
        for r in rects:
            cs, ce = r["cs"], r["ce"]
            a, b = max(cs, abs_cs), min(ce, abs_ce)
            if b <= a:
                continue
            x0, y0, x1, y1 = r["rect"]
            span = ce - cs
            if span > 0:
                nx0 = x0 + (a - cs) / span * (x1 - x0)
                nx1 = x0 + (b - cs) / span * (x1 - x0)
            else:
                nx0, nx1 = x0, x1
            clipped.append({"page": r["page"], "rect": [nx0, y0, nx1, y1]})
        if clipped:
            chunk["bbox"] = clipped
            chunk["page"] = clipped[0]["page"]
