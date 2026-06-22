"""Unit tests for `parse_document` across the supported knowledge sources.

Pure — no DB, no network. Each parser must return a `ParsedDocument` whose
`page_spans` tile `[0, len(text))` contiguously (the invariant `page_for_offset`
and the chunker depend on), with bbox/spans empty for every non-PDF type (they
ride the text-highlight path). Binary types (.pptx/.xlsx) must dispatch away from
the `_parse_txt` fallback, which would otherwise produce garbage text.
"""
from __future__ import annotations

import io

import openpyxl
from docx import Document as DocxDocument
from pptx import Presentation
from pptx.util import Inches

import fitz

from app.ingestion.chunker import chunk_document
from app.ingestion.parser import ParsedDocument, parse_document


def _assert_spans_tile(doc: ParsedDocument) -> None:
    """page_spans cover [0, len(text)) with no gaps/overlaps, pages ascending."""
    assert doc.page_spans, "must have at least one page span"
    assert doc.page_spans[0][1] == 0
    assert doc.page_spans[-1][2] == len(doc.text)
    for (p_prev, _s_prev, e_prev), (p_cur, s_cur, _e_cur) in zip(
        doc.page_spans, doc.page_spans[1:]
    ):
        assert s_cur == e_prev, "spans must be contiguous (no gap/overlap)"
        assert p_cur == p_prev + 1, "page numbers ascend by 1"


def _assert_text_path(doc: ParsedDocument) -> None:
    """Non-PDF sources carry no bboxes/page_dims (they highlight over text)."""
    assert doc.spans == []
    assert doc.page_dims == {}
    _assert_spans_tile(doc)


# --- plain text / markdown ---------------------------------------------------


def test_txt_roundtrips():
    doc = parse_document(b"hello world\nsecond line", "text/plain", "notes.txt")
    assert doc.text == "hello world\nsecond line"
    _assert_text_path(doc)


def test_md_is_raw_text_not_stripped():
    raw = "# Title\n\n- a bullet with **bold**\n\n[link](http://x)"
    doc = parse_document(raw.encode(), "", "README.md")
    # Markdown syntax is preserved so offsets map 1:1 to the highlight view.
    assert doc.text == raw
    _assert_text_path(doc)


# --- html --------------------------------------------------------------------


def test_html_extracts_text_drops_scripts_and_tags():
    html = (
        b"<html><head><style>.x{color:red}</style>"
        b"<script>var a=1;</script></head>"
        b"<body><h1>Heading</h1><p>Some body text.</p></body></html>"
    )
    doc = parse_document(html, "text/html", "page.html")
    assert "Heading" in doc.text
    assert "Some body text." in doc.text
    assert "var a" not in doc.text  # script dropped
    assert "color:red" not in doc.text  # style dropped
    assert "<" not in doc.text  # tags stripped
    _assert_text_path(doc)


# --- csv ---------------------------------------------------------------------


def test_csv_becomes_markdown_table():
    csv = b"name,age\nAlice,30\nBob,25\n"
    doc = parse_document(csv, "text/csv", "people.csv")
    assert "| name | age |" in doc.text
    assert "| --- | --- |" in doc.text
    assert "| Alice | 30 |" in doc.text
    _assert_text_path(doc)


def test_csv_escapes_pipes_in_cells():
    doc = parse_document(b"a,b\nx|y,z\n", "text/csv", "p.csv")
    assert "x\\|y" in doc.text
    _assert_text_path(doc)


# --- pptx (binary — must not fall through to the txt path) -------------------


def _build_pptx(slide_texts: list[str]) -> bytes:
    prs = Presentation()
    blank = prs.slide_layouts[6]  # no placeholders
    for body in slide_texts:
        slide = prs.slides.add_slide(blank)
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(2))
        box.text_frame.text = body
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def test_pptx_one_page_per_slide():
    data = _build_pptx(["First slide body", "Second slide body"])
    doc = parse_document(data, "", "deck.pptx")
    assert "First slide body" in doc.text
    assert "Second slide body" in doc.text
    assert doc.page_count == 2
    _assert_text_path(doc)


def test_pptx_dispatches_by_extension_not_garbled_as_text():
    data = _build_pptx(["Only slide"])
    # A binary zip decoded as utf-8 would be garbage; correct dispatch parses it.
    doc = parse_document(data, "application/octet-stream", "deck.pptx")
    assert "Only slide" in doc.text


# --- xlsx (binary — one page per sheet) --------------------------------------


def _build_xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title=title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_one_page_per_sheet_as_markdown():
    data = _build_xlsx(
        {
            "Sales": [["q", "total"], ["Q1", 100], ["Q2", 200]],
            "Costs": [["q", "total"], ["Q1", 50]],
        }
    )
    doc = parse_document(data, "", "book.xlsx")
    assert "# Sales" in doc.text
    assert "# Costs" in doc.text
    assert "| q | total |" in doc.text
    assert "| Q1 | 100 |" in doc.text
    assert doc.page_count == 2
    _assert_text_path(doc)


# --- docx (regression: existing path still works) ----------------------------


def test_docx_still_parses():
    d = DocxDocument()
    d.add_paragraph("Paragraph one.")
    d.add_paragraph("Paragraph two.")
    buf = io.BytesIO()
    d.save(buf)
    doc = parse_document(buf.getvalue(), "", "doc.docx")
    assert "Paragraph one." in doc.text
    assert "Paragraph two." in doc.text
    _assert_text_path(doc)


# --- empty-input guards (must not crash, must stay valid) --------------------


def test_empty_csv_is_valid_empty_doc():
    doc = parse_document(b"", "text/csv", "empty.csv")
    assert doc.text == ""
    _assert_spans_tile(doc)


def test_empty_pptx_is_valid_doc():
    prs = Presentation()
    buf = io.BytesIO()
    prs.save(buf)
    doc = parse_document(buf.getvalue(), "", "empty.pptx")
    # No slides -> empty text, still a valid single span.
    _assert_spans_tile(doc)


# --- pdf table-aware chunking ------------------------------------------------


def _build_table_pdf(
    intro: str, cells: list[list[str]], outro: str
) -> bytes:
    """A one-page PDF: intro text, a ruled grid table, then outro text."""
    doc = fitz.open()
    page = doc.new_page(width=400, height=400)
    page.insert_text((40, 40), intro, fontsize=11)
    x0, y0, col_w, row_h = 40, 80, 150, 30
    for r, rowvals in enumerate(cells):
        for c, val in enumerate(rowvals):
            rect = fitz.Rect(
                x0 + c * col_w, y0 + r * row_h,
                x0 + (c + 1) * col_w, y0 + (r + 1) * row_h,
            )
            page.draw_rect(rect)
            page.insert_text((rect.x0 + 5, rect.y0 + 20), val, fontsize=11)
    page.insert_text((40, y0 + len(cells) * row_h + 40), outro, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def test_pdf_table_becomes_one_atomic_markdown_chunk():
    cells = [["Quarter", "Revenue"], ["Q1", "100"], ["Q2", "200"]]
    data = _build_table_pdf(
        "Quarterly results are summarized below.",
        cells,
        "Growth was strong across both quarters.",
    )
    doc = parse_document(data, "application/pdf", "report.pdf")

    # The table is serialized to markdown in the extracted text.
    assert "| Quarter | Revenue |" in doc.text
    assert "| --- | --- |" in doc.text
    assert "| Q1 | 100 |" in doc.text
    # Surrounding prose is preserved, in reading order around the table.
    assert doc.text.index("summarized") < doc.text.index("| Quarter")
    assert doc.text.index("| Q2 | 200 |") < doc.text.index("Growth was strong")

    # Cell text is not double-emitted (it lives only inside the markdown row).
    assert doc.text.count("Q1") == 1

    # One atomic range, exactly covering the markdown block.
    assert len(doc.atomic_ranges) == 1
    a, b = doc.atomic_ranges[0]
    md = doc.text[a:b]
    assert md.startswith("| Quarter | Revenue |")
    assert md.rstrip().endswith("| Q2 | 200 |")

    # A single synthetic span carries the whole-table bbox over that range.
    table_spans = [s for s in doc.spans if s.char_start == a and s.char_end == b]
    assert len(table_spans) == 1
    assert table_spans[0].bbox[0] < table_spans[0].bbox[2]  # a real rectangle

    # End-to-end: the chunker keeps the whole table in one chunk.
    chunks = chunk_document(doc)
    holding = [c for c in chunks if "| Quarter | Revenue |" in c["content"]]
    assert len(holding) == 1
    assert "| Q1 | 100 |" in holding[0]["content"]
    assert "| Q2 | 200 |" in holding[0]["content"]


def test_pdf_without_tables_has_no_atomic_ranges():
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 60), "Just a paragraph of ordinary prose, no tables here.")
    data = doc.tobytes()
    doc.close()
    parsed = parse_document(data, "application/pdf", "plain.pdf")
    assert parsed.atomic_ranges == []
    assert "ordinary prose" in parsed.text
