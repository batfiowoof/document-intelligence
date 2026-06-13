"""Document parsing. Produces a single extracted-text string plus page spans
so chunks can be mapped back to a page number and character range — the
ground truth for citation highlighting.
"""
from __future__ import annotations

from dataclasses import dataclass

import fitz  # pymupdf
from docx import Document as DocxDocument


@dataclass
class ParsedDocument:
    text: str
    # (page_number_1_indexed, char_start, char_end) within `text`
    page_spans: list[tuple[int, int, int]]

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
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for i, page in enumerate(doc, start=1):
        page_text = page.get_text("text")
        start = cursor
        parts.append(page_text)
        cursor += len(page_text)
        # separator newline between pages
        parts.append("\n")
        cursor += 1
        spans.append((i, start, cursor))
    doc.close()
    return ParsedDocument(text="".join(parts), page_spans=spans)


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
