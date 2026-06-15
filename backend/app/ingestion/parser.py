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


import fitz  # pymupdf
from docx import Document as DocxDocument


@dataclass
class SpanBox:
    """A run of text and where it sits on the page (PDF points, top-left origin)."""

    char_start: int
    char_end: int
    page: int
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1


@dataclass
class ParsedDocument:
    text: str
    # (page_number_1_indexed, char_start, char_end) within `text`
    page_spans: list[tuple[int, int, int]]
    # Per-span bboxes (PDFs only; empty for docx/txt — they keep the text path).
    spans: list[SpanBox] = field(default_factory=list)
    # page_number -> [width, height] in PDF points (PDFs only).
    page_dims: dict[int, tuple[float, float]] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.page_spans)

    def page_for_offset(self, offset: int) -> int:
        for page, start, end in self.page_spans:
            if start <= offset < end:
                return page
        return self.page_spans[-1][0] if self.page_spans else 1


def _parse_pdf(data: bytes) -> ParsedDocument:
    doc = fitz.open(stream=data, filetype="pdf")
    parts: list[str] = []
    page_spans: list[tuple[int, int, int]] = []
    spans: list[SpanBox] = []
    page_dims: dict[int, tuple[float, float]] = {}
    cursor = 0

    for i, page in enumerate(doc, start=1):
        page_start = cursor
        page_dims[i] = (page.rect.width, page.rect.height)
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
                    start = cursor
                    parts.append(txt)
                    cursor += len(txt)
                    spans.append(
                        SpanBox(
                            char_start=start,
                            char_end=cursor,
                            page=i,
                            bbox=tuple(span["bbox"]),
                        )
                    )
                # newline between lines (not part of any span)
                parts.append("\n")
                cursor += 1
            # blank line between blocks for readability
            parts.append("\n")
            cursor += 1
        page_spans.append((i, page_start, cursor))

    doc.close()
    return ParsedDocument(
        text="".join(parts),
        page_spans=page_spans,
        spans=spans,
        page_dims=page_dims,
    )


def _parse_docx(data: bytes) -> ParsedDocument:
    import io

    doc = DocxDocument(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    return ParsedDocument(text=text, page_spans=[(1, 0, len(text))])


def _parse_txt(data: bytes) -> ParsedDocument:
    text = data.decode("utf-8", errors="replace")
    return ParsedDocument(text=text, page_spans=[(1, 0, len(text))])


def parse_document(data: bytes, mime: str, filename: str) -> ParsedDocument:
    name = filename.lower()
    if mime == "application/pdf" or name.endswith(".pdf"):
        return _parse_pdf(data)
    if name.endswith(".docx") or "wordprocessingml" in mime:
        return _parse_docx(data)
    return _parse_txt(data)
