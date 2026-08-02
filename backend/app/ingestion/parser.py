"""Document parsing. Produces a single extracted-text string plus page spans
so chunks can be mapped back to a page number and character range — the
ground truth for citation highlighting.

For PDFs we additionally capture per-span **bounding boxes** in the *same* pass
that builds the extracted text. This is load-bearing: `extracted_text` (the
char-offset ground truth) and the bboxes must come from one iteration, or the
offsets won't line up with the boxes and both the text highlight and the PDF
overlay break. The chunker (chunker.py) maps each chunk's char range onto these
spans to produce highlight rects; the frontend renders those over the PDF.

Bbox coordinates are PyMuPDF's top-left-origin PDF points, matching `page.rect`
(stored in `page_dims`) — which lines up with the CSS top-left origin used by the
rendered PDF, so the frontend transform is a plain `point * scale`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


import fitz  # pymupdf
from docx import Document as DocxDocument

from app.ingestion.headings import (
    Heading,
    docx_heading_level,
    headings_from_markdown,
    headings_from_pdf_fonts,
    headings_from_pdf_toc,
)

# PyMuPDF span flag bits: 0 superscript, 1 italic, 2 serifed, 3 monospaced, 4 bold.
_FLAG_BOLD = 1 << 4


@dataclass
class SpanBox:
    """A run of text and where it sits on the page (PDF points, top-left origin)."""

    char_start: int
    char_end: int
    page: int
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1
    # True for the synthetic span covering a whole serialized table. Its char range
    # is markdown rows that don't map linearly onto the single table rect, so the
    # query-time narrowing (app/rag/highlight.py) skips table chunks and keeps the
    # whole-table highlight.
    is_table: bool = False
    # Font size/weight, used only by the heading fallback in headings.py when a PDF
    # carries no outline. Already present in PyMuPDF's span dict — previously
    # discarded. Defaults keep every non-PDF parser's SpanBox construction valid.
    size: float = 0.0
    bold: bool = False


@dataclass
class ParsedDocument:
    text: str
    # (page_number_1_indexed, char_start, char_end) within `text`
    page_spans: list[tuple[int, int, int]]
    # Per-span bboxes (PDFs only; empty for docx/txt — they keep the text path).
    spans: list[SpanBox] = field(default_factory=list)
    # page_number -> [width, height] in PDF points (PDFs only).
    page_dims: dict[int, tuple[float, float]] = field(default_factory=dict)
    # Char ranges [start, end) the chunker must keep whole (never split across a
    # chunk boundary) even past CHUNK_SIZE — e.g. a serialized table, so its rows
    # aren't cut apart. Empty for everything else (chunking is then unchanged).
    atomic_ranges: list[tuple[int, int]] = field(default_factory=list)
    # Detected headings in document order (see headings.py). Empty means "no
    # structure found" — app/ingestion/sections.py then produces a single synthetic
    # root section, so downstream code never special-cases a flat document.
    headings: list[Heading] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.page_spans)

    def page_for_offset(self, offset: int) -> int:
        for page, start, end in self.page_spans:
            if start <= offset < end:
                return page
        return self.page_spans[-1][0] if self.page_spans else 1


def _extract_tables(page) -> list[tuple[Any, str]]:
    """Detected tables on a page as `(rect, markdown)`, or `[]`.

    `find_tables()` is heuristic, so we guard every call and drop degenerate
    detections (a single cell/row/column — usually a false positive). On any
    failure the page just falls back to the plain text path (never breaks ingest).
    """
    try:
        found = page.find_tables()
    except Exception:
        return []
    out: list[tuple[Any, str]] = []
    for t in getattr(found, "tables", []):
        try:
            rows = [["" if c is None else str(c) for c in r] for r in t.extract()]
        except Exception:
            continue
        if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
            continue  # not a real table
        md = _rows_to_markdown(rows)
        if md:
            out.append((fitz.Rect(t.bbox), md))
    return out


def _parse_pdf(data: bytes) -> ParsedDocument:
    doc = fitz.open(stream=data, filetype="pdf")
    parts: list[str] = []
    page_spans: list[tuple[int, int, int]] = []
    spans: list[SpanBox] = []
    page_dims: dict[int, tuple[float, float]] = {}
    atomic_ranges: list[tuple[int, int]] = []
    cursor = 0

    for i, page in enumerate(doc, start=1):
        page_start = cursor
        page_dims[i] = (page.rect.width, page.rect.height)
        # Tables are detected up front; their cell spans are skipped below and the
        # table is re-emitted once as a single markdown block (kept whole by the
        # chunker via `atomic_ranges`) so a table isn't split across chunks.
        tables = _extract_tables(page)
        emitted = [False] * len(tables)

        def _table_at(bbox) -> int | None:
            cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
            for ti, (rect, _md) in enumerate(tables):
                if rect.contains((cx, cy)):
                    return ti
            return None

        # One pass over blocks -> lines -> spans, appending span text to the
        # shared buffer while recording each span's char range + bbox.
        data_dict = page.get_text("dict")
        for block in data_dict.get("blocks", []):
            if block.get("type") != 0:  # 0 == text block (skip images)
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    txt = span.get("text", "")
                    if not txt:
                        continue
                    ti = _table_at(span["bbox"]) if tables else None
                    if ti is not None:
                        # First cell of this table -> drop in the markdown block in
                        # the table's reading position; the cell spans themselves are
                        # skipped (their text now lives in the markdown).
                        if not emitted[ti]:
                            rect, md = tables[ti]
                            if parts and not parts[-1].endswith("\n"):
                                parts.append("\n")
                                cursor += 1
                            t_start = cursor
                            parts.append(md)
                            cursor += len(md)
                            spans.append(
                                SpanBox(t_start, cursor, i, tuple(rect), is_table=True)
                            )
                            atomic_ranges.append((t_start, cursor))
                            parts.append("\n")
                            cursor += 1
                            emitted[ti] = True
                        continue
                    start = cursor
                    parts.append(txt)
                    cursor += len(txt)
                    spans.append(
                        SpanBox(
                            char_start=start,
                            char_end=cursor,
                            page=i,
                            bbox=tuple(span["bbox"]),
                            size=float(span.get("size", 0.0)),
                            bold=bool(int(span.get("flags", 0)) & _FLAG_BOLD),
                        )
                    )
                # newline between lines (not part of any span)
                parts.append("\n")
                cursor += 1
            # blank line between blocks for readability
            parts.append("\n")
            cursor += 1
        page_spans.append((i, page_start, cursor))

    text = "".join(parts)
    # The PDF's own outline is exact structure; only fall back to the font
    # heuristic when there isn't one (or it yields nothing usable), since a wrong
    # heading is worse than none — see headings.py.
    try:
        toc = doc.get_toc()
    except Exception:
        toc = []
    headings = headings_from_pdf_toc(toc, text, page_spans) if toc else []
    if not headings:
        headings = headings_from_pdf_fonts(spans, text)

    doc.close()
    return ParsedDocument(
        text=text,
        page_spans=page_spans,
        spans=spans,
        page_dims=page_dims,
        atomic_ranges=atomic_ranges,
        headings=headings,
    )


def _parse_docx(data: bytes) -> ParsedDocument:
    import io

    doc = DocxDocument(io.BytesIO(data))
    # Accumulated with a running cursor rather than "\n".join(...) so each
    # paragraph's char range is known and a Heading style can be turned into a
    # real offset. The emitted text is byte-identical to the join.
    parts: list[str] = []
    headings: list[Heading] = []
    cursor = 0
    for i, para in enumerate(doc.paragraphs):
        if i:
            parts.append("\n")
            cursor += 1
        txt = para.text
        start = cursor
        parts.append(txt)
        cursor += len(txt)
        level = docx_heading_level(getattr(para, "style", None))
        if level and txt.strip():
            headings.append(
                Heading(
                    char_start=start,
                    char_end=cursor,
                    level=level,
                    title=txt.strip(),
                    page=1,
                )
            )
    text = "".join(parts)
    return ParsedDocument(
        text=text, page_spans=[(1, 0, len(text))], headings=headings
    )


def _parse_txt(data: bytes) -> ParsedDocument:
    text = data.decode("utf-8", errors="replace")
    return ParsedDocument(text=text, page_spans=[(1, 0, len(text))])


def _single_page(text: str) -> ParsedDocument:
    """A text-path document: one page over the whole text, no spans/bboxes."""
    return ParsedDocument(text=text, page_spans=[(1, 0, len(text))])


def _pages_to_doc(
    pages: list[str], title_from_first_line: bool = False
) -> ParsedDocument:
    """Join per-"page" text blocks (slides, sheets) into one buffer, tiling
    `page_spans` contiguously over `[0, len(text))` so `page_for_offset` and the
    chunker stay exact. Blank pages still get a (zero-width) span so page numbers
    line up. No bboxes — these ride the text-highlight path.

    `title_from_first_line` emits one level-1 heading per page from that page's
    first line. Slides and sheets are inherently one-section-per-page, and both
    callers already put the title there (a slide's title box, `# {sheet name}`),
    so this is exact structure rather than a guess."""
    parts: list[str] = []
    page_spans: list[tuple[int, int, int]] = []
    headings: list[Heading] = []
    cursor = 0
    for i, block in enumerate(pages, start=1):
        start = cursor
        if title_from_first_line:
            first = block.split("\n", 1)[0]
            title = first.lstrip("#").strip()
            if title:
                headings.append(
                    Heading(
                        char_start=start,
                        char_end=start + len(first),
                        level=1,
                        title=title,
                        page=i,
                    )
                )
        parts.append(block)
        cursor += len(block)
        # Separator between pages, folded into this page's span so the spans
        # tile [0, len(text)) with no gaps (page_for_offset never falls through).
        if i < len(pages):
            parts.append("\n\n")
            cursor += 2
        page_spans.append((i, start, cursor))
    if not page_spans:
        page_spans = [(1, 0, 0)]
    return ParsedDocument(
        text="".join(parts), page_spans=page_spans, headings=headings
    )


def _parse_md(data: bytes) -> ParsedDocument:
    # Markdown is stored as raw UTF-8 so char offsets map 1:1 to the rendered
    # text-highlight view — do not strip syntax. That also makes the ATX headings
    # exact structure at zero cost.
    doc = _parse_txt(data)
    doc.headings = headings_from_markdown(doc.text, doc.page_for_offset)
    return doc


def _parse_html(data: bytes) -> ParsedDocument:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    # Collapse the runs of blank lines BeautifulSoup leaves between block tags.
    lines = [ln.strip() for ln in text.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return _single_page(text)


def _parse_pptx(data: bytes) -> ParsedDocument:
    import io

    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    pages: list[str] = []
    for slide in prs.slides:
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    line = "".join(run.text for run in para.runs)
                    if line.strip():
                        lines.append(line)
        pages.append("\n".join(lines))
    return _pages_to_doc(pages, title_from_first_line=True)


def _rows_to_markdown(rows: list[list[str]]) -> str:
    """Render rows as a GitHub-flavored markdown table (first row = header)."""
    rows = [r for r in rows if any(cell.strip() for cell in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)

    def cell(v: str) -> str:
        return v.replace("|", "\\|").replace("\n", " ").strip()

    def row(r: list[str]) -> str:
        padded = list(r) + [""] * (width - len(r))
        return "| " + " | ".join(cell(c) for c in padded) + " |"

    header = row(rows[0])
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = [row(r) for r in rows[1:]]
    return "\n".join([header, sep, *body])


def _parse_csv(data: bytes) -> ParsedDocument:
    import csv
    import io

    text = data.decode("utf-8-sig", errors="replace")
    rows = [list(r) for r in csv.reader(io.StringIO(text))]
    return _single_page(_rows_to_markdown(rows))


def _parse_xlsx(data: bytes) -> ParsedDocument:
    import io

    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    pages: list[str] = []
    for ws in wb.worksheets:
        rows = [
            ["" if c is None else str(c) for c in row]
            for row in ws.iter_rows(values_only=True)
        ]
        table = _rows_to_markdown(rows)
        pages.append(f"# {ws.title}\n\n{table}" if table else f"# {ws.title}")
    wb.close()
    return _pages_to_doc(pages, title_from_first_line=True)


def parse_document(data: bytes, mime: str, filename: str) -> ParsedDocument:
    # Dispatch by extension first (browser-supplied MIME is unreliable, and the
    # `_parse_txt` fallback would silently turn a binary .pptx/.xlsx into garbage
    # text), MIME second. Every binary type must match before the txt fallback.
    name = filename.lower()
    if mime == "application/pdf" or name.endswith(".pdf"):
        return _parse_pdf(data)
    if name.endswith(".docx") or "wordprocessingml" in mime:
        return _parse_docx(data)
    if name.endswith(".pptx") or "presentationml" in mime:
        return _parse_pptx(data)
    if name.endswith(".xlsx") or "spreadsheetml" in mime:
        return _parse_xlsx(data)
    if name.endswith((".html", ".htm")) or mime == "text/html":
        return _parse_html(data)
    if name.endswith(".csv") or mime == "text/csv":
        return _parse_csv(data)
    if name.endswith((".md", ".markdown")):
        return _parse_md(data)
    return _parse_txt(data)
