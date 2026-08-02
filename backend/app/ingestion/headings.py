"""Heading detection — the raw material for the document section tree.

Each extractor returns `Heading` records carrying **char offsets into the
document's extracted text**, the same coordinate space as `chunks.char_start`.
That is the whole point: a section's bounds have to be comparable to a chunk's
bounds, or retrieval can't expand a chunk to its enclosing section and the
frontend can't jump to a section from the outline.

Reliability, best to worst:

  markdown ATX    exact       — the `#` markers are literally in the text
  docx styles     exact       — `Heading 1..9` is explicit structure
  pdf get_toc()   near-exact  — the PDF's own outline; only the offset lookup is fuzzy
  pdf font sizes  heuristic   — the fallback, and the one that can be wrong

The font heuristic is deliberately conservative. A *wrong* heading is worse than
no heading here, because the breadcrumb it produces gets prepended to the
embedded text (app/ingestion/chunker.py) — a confidently mislabelled section
actively poisons retrieval, whereas a missing one just falls back to the document
root. Hence: at most 3 heading sizes, a hard length cap, and no promotion of
lines that merely look numbered.

This module must not import from `parser` at runtime (parser imports it), so the
`SpanBox` reference is type-checking only and every entry point takes plain data.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterable

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a circular import
    from app.ingestion.parser import SpanBox


@dataclass
class Heading:
    """One detected heading and the char range of its *title text*.

    `char_start`/`char_end` bound the heading line itself, not its body — the
    section builder derives the body extent from where the next heading starts.
    """

    char_start: int
    char_end: int
    level: int  # 1-based; may exceed 3, build_sections() clamps
    title: str
    page: int


# A heading is a label, not a paragraph. Anything longer than this in a big font
# is body text that happens to be emphasised.
MAX_TITLE_CHARS = 120
# Bold-only candidates (body-sized but bold) get a tighter cap — bold is a much
# weaker signal than size, and bold *runs inside* a paragraph are common.
MAX_BOLD_TITLE_CHARS = 80
# A heading must be meaningfully larger than body text. 1.15 is low enough to
# catch 12pt-on-10.5pt-body and high enough to ignore font-size jitter.
SIZE_RATIO = 1.15
# PDFs have font-size noise; past three distinct sizes you are labelling
# emphasis, not structure.
MAX_PDF_LEVELS = 3

# Section numbering: "2 Scope", "4.2.1 Retention". Depth = number of components.
# Deliberately does NOT match "1. Introduction" (a lone digit + period is far more
# often a list item), so numbering only *refines* a heading found by font signal.
_NUMBERING_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+\S")

# ATX headings. Trailing "#"s are the optional closing sequence and are stripped.
_ATX_RE = re.compile(r"^(#{1,6})[ \t]+(\S.*?)[ \t]*#*[ \t]*$", re.MULTILINE)
# Fenced code blocks — "# foo" inside one is a comment, not a heading.
_FENCE_RE = re.compile(r"^(?:```|~~~).*?(?:^(?:```|~~~)[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)

# "Heading 2" (style name) or "Heading2" (style id, which stays English even when
# Word's UI is localized — that's why both are checked).
_DOCX_HEADING_RE = re.compile(r"^heading\s*(\d+)$", re.IGNORECASE)


def _page_at(page_for_offset: Callable[[int], int] | None, offset: int) -> int:
    return page_for_offset(offset) if page_for_offset else 1


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------


def headings_from_markdown(
    text: str, page_for_offset: Callable[[int], int] | None = None
) -> list[Heading]:
    """ATX (`#`..`######`) headings, skipping fenced code blocks.

    Offsets are exact and free: `_parse_md` keeps the raw UTF-8 precisely so the
    text the user sees is the text we index.
    """
    fences = [(m.start(), m.end()) for m in _FENCE_RE.finditer(text)]

    def in_fence(pos: int) -> bool:
        return any(a <= pos < b for a, b in fences)

    out: list[Heading] = []
    for m in _ATX_RE.finditer(text):
        if in_fence(m.start()):
            continue
        title = m.group(2).strip()
        if not title:
            continue
        out.append(
            Heading(
                char_start=m.start(),
                char_end=m.end(),
                level=len(m.group(1)),
                title=title,
                page=_page_at(page_for_offset, m.start()),
            )
        )
    return out


# --------------------------------------------------------------------------
# DOCX
# --------------------------------------------------------------------------


def docx_heading_level(style) -> int | None:
    """Outline level for a python-docx paragraph style, or None if it isn't one.

    Checks `name` first (`"Heading 1"`), then `style_id` (`"Heading1"`), because
    a non-English Word localizes the name but not the id. `Title`/`Subtitle` are
    mapped to 1/2 — Word treats them as document structure, and a document whose
    only structure is a Title still deserves a root section with a real name.
    """
    if style is None:
        return None
    for attr in ("name", "style_id"):
        raw = getattr(style, attr, None)
        if not raw:
            continue
        value = str(raw).strip()
        m = _DOCX_HEADING_RE.match(value)
        if m:
            return max(1, int(m.group(1)))
        low = value.lower()
        if low == "title":
            return 1
        if low == "subtitle":
            return 2
    return None


# --------------------------------------------------------------------------
# PDF — outline (TOC) path
# --------------------------------------------------------------------------


def _compact(s: str) -> tuple[str, list[int]]:
    """Whitespace-stripped copy of `s` plus a map back to original indices.

    PDF text extraction breaks a heading across spans and lines, so the extracted
    text may read "Parental\nLeave" where the TOC says "Parental Leave". Matching
    on the whitespace-free forms makes the lookup robust to both.
    """
    chars: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(s):
        if not ch.isspace():
            chars.append(ch)
            index.append(i)
    return "".join(chars), index


def headings_from_pdf_toc(
    toc: list, text: str, page_spans: list[tuple[int, int, int]]
) -> list[Heading]:
    """Map a PyMuPDF `doc.get_toc()` outline onto char offsets in `text`.

    `toc` entries are `[level, title, page]`. The title is located inside that
    page's char span; a title that can't be found (common with scanned or
    re-flowed PDFs) anchors at the page start rather than being dropped — the
    outline is still correct structure even when the offset is approximate.
    """
    spans_by_page = {p: (s, e) for p, s, e in page_spans}
    out: list[Heading] = []
    for entry in toc or []:
        if len(entry) < 3:
            continue
        level, title, page = entry[0], str(entry[1]).strip(), entry[2]
        if not title or level < 1:
            continue
        bounds = spans_by_page.get(page)
        if bounds is None:
            continue
        page_start, page_end = bounds
        compact_page, index = _compact(text[page_start:page_end])
        compact_title, _ = _compact(title)
        pos = compact_page.find(compact_title) if compact_title else -1
        if pos != -1 and compact_title:
            char_start = page_start + index[pos]
            char_end = page_start + index[pos + len(compact_title) - 1] + 1
        else:
            char_start = char_end = page_start
        out.append(
            Heading(
                char_start=char_start,
                char_end=char_end,
                level=int(level),
                title=title,
                page=int(page),
            )
        )
    out.sort(key=lambda h: h.char_start)
    return out


# --------------------------------------------------------------------------
# PDF — font heuristic fallback
# --------------------------------------------------------------------------


@dataclass
class _Line:
    char_start: int
    char_end: int
    page: int
    size: float
    bold: bool
    text: str


def _group_lines(spans: Iterable["SpanBox"], text: str) -> list[_Line]:
    """Group spans back into physical lines.

    The parser emits spans in reading order and writes a "\\n" after each line, so
    a line is a maximal run of spans on the same page that vertically overlap and
    are char-contiguous (allowing the couple of separator chars between them).
    Table spans are excluded — a serialized table is not a heading.
    """
    lines: list[_Line] = []
    cur: _Line | None = None
    cur_y: tuple[float, float] = (0.0, 0.0)
    for s in spans:
        if getattr(s, "is_table", False):
            cur = None
            continue
        y0, y1 = s.bbox[1], s.bbox[3]
        same_line = (
            cur is not None
            and cur.page == s.page
            and y0 < cur_y[1]
            and y1 > cur_y[0]
            and s.char_start <= cur.char_end + 2
        )
        if same_line and cur is not None:
            cur.char_end = max(cur.char_end, s.char_end)
            cur.size = max(cur.size, s.size)
            cur.bold = cur.bold or s.bold
            cur_y = (min(cur_y[0], y0), max(cur_y[1], y1))
        else:
            if cur is not None:
                cur.text = text[cur.char_start : cur.char_end]
                lines.append(cur)
            cur = _Line(s.char_start, s.char_end, s.page, s.size, s.bold, "")
            cur_y = (y0, y1)
    if cur is not None:
        cur.text = text[cur.char_start : cur.char_end]
        lines.append(cur)
    return lines


def _body_size(lines: list[_Line]) -> float:
    """Modal font size weighted by character count — i.e. the body text size.

    Weighting by characters (not by line count) matters: a report can have more
    heading *lines* than body lines on a title page, but body text always wins on
    total characters.
    """
    weights: Counter[float] = Counter()
    for ln in lines:
        n = len(ln.text.strip())
        if n:
            weights[round(ln.size, 1)] += n
    if not weights:
        return 0.0
    return weights.most_common(1)[0][0]


def headings_from_pdf_fonts(
    spans: Iterable["SpanBox"], text: str
) -> list[Heading]:
    """Heading detection from font size / weight, for PDFs with no outline.

    A line is a candidate when it is short, doesn't read like a sentence, and is
    either meaningfully larger than body text or bold at body size. Candidate
    sizes are then collapsed to at most three levels (largest = H1); bold-only
    candidates sit at the deepest level in use. Section numbering ("4.2.1 …")
    overrides the font-derived depth when present, since it states the depth
    outright and is immune to font noise.
    """
    lines = _group_lines(spans, text)
    if not lines:
        return []
    body = _body_size(lines)
    if body <= 0:
        return []

    candidates: list[tuple[_Line, str, bool]] = []  # (line, title, size_based)
    for ln in lines:
        title = " ".join(ln.text.split())
        if not title or len(title) > MAX_TITLE_CHARS:
            continue
        if title.endswith((".", ",", ";", ":")) and not _NUMBERING_RE.match(title):
            continue  # reads like a sentence, not a label
        big = ln.size > body * SIZE_RATIO
        bold_at_body = (
            ln.bold and ln.size >= body * 0.99 and len(title) <= MAX_BOLD_TITLE_CHARS
        )
        if big or bold_at_body:
            candidates.append((ln, title, big))
    if not candidates:
        return []

    # Largest sizes become the shallowest levels; cap at 3 so font jitter can't
    # invent a 6-deep tree.
    sizes = sorted({round(ln.size, 1) for ln, _t, big in candidates if big}, reverse=True)
    sizes = sizes[:MAX_PDF_LEVELS]
    level_for_size = {sz: i + 1 for i, sz in enumerate(sizes)}
    deepest = len(sizes) + 1 if sizes else 1

    out: list[Heading] = []
    for ln, title, big in candidates:
        if big:
            level = level_for_size.get(round(ln.size, 1))
            if level is None:
                continue  # a size that didn't make the top-3 cut
        else:
            level = min(deepest, MAX_PDF_LEVELS)
        m = _NUMBERING_RE.match(title)
        if m:
            level = min(MAX_PDF_LEVELS, m.group(1).count(".") + 1)
        out.append(
            Heading(
                char_start=ln.char_start,
                char_end=ln.char_end,
                level=level,
                title=title,
                page=ln.page,
            )
        )
    return out
