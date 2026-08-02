"""Unit tests for heading detection (`app/ingestion/headings.py`).

Pure — no DB, no network. The load-bearing property throughout is that a
heading's `char_start`/`char_end` index the *same* text the chunker will slice,
so a section's bounds are comparable to a chunk's. Every assertion below checks
the offsets round-trip, not just that a title was found.

The font-heuristic tests also pin the conservative bias: a wrong heading is worse
than no heading, because the breadcrumb it produces gets embedded.
"""
from __future__ import annotations

import io

import fitz
from docx import Document as DocxDocument

from app.ingestion.headings import (
    docx_heading_level,
    headings_from_markdown,
    headings_from_pdf_fonts,
    headings_from_pdf_toc,
)
from app.ingestion.parser import parse_document


# --- markdown ATX ------------------------------------------------------------


def test_markdown_levels_and_exact_offsets():
    text = "# One\n\nbody\n\n## Two\n\nmore\n\n### Three\n"
    hs = headings_from_markdown(text)
    assert [(h.level, h.title) for h in hs] == [
        (1, "One"),
        (2, "Two"),
        (3, "Three"),
    ]
    for h in hs:
        # The recorded range is exactly the heading line, markers included.
        assert text[h.char_start : h.char_end].strip().endswith(h.title)
        assert text[h.char_start] == "#"


def test_markdown_ignores_headings_inside_code_fences():
    text = "# Real\n\n```python\n# not a heading\nx = 1\n```\n\n## Also real\n"
    titles = [h.title for h in headings_from_markdown(text)]
    assert titles == ["Real", "Also real"]


def test_markdown_strips_closing_hashes_and_skips_empty():
    text = "## Title ##\n\n#\n\n#no-space-not-atx\n"
    hs = headings_from_markdown(text)
    assert [h.title for h in hs] == ["Title"]


def test_markdown_page_lookup_is_used():
    text = "# A\n\nbody\n\n# B\n"
    # Pretend everything past offset 8 is page 2.
    hs = headings_from_markdown(text, lambda off: 1 if off < 8 else 2)
    assert [h.page for h in hs] == [1, 2]


# --- docx styles -------------------------------------------------------------


def test_docx_heading_level_from_name_id_and_title():
    class Style:
        def __init__(self, name=None, style_id=None):
            self.name = name
            self.style_id = style_id

    assert docx_heading_level(Style(name="Heading 1")) == 1
    assert docx_heading_level(Style(name="Heading 3")) == 3
    # Localized name, English style id — the fallback that keeps non-English Word working.
    assert docx_heading_level(Style(name="Заглавие 2", style_id="Heading2")) == 2
    assert docx_heading_level(Style(name="Title")) == 1
    assert docx_heading_level(Style(name="Subtitle")) == 2
    assert docx_heading_level(Style(name="Normal")) is None
    assert docx_heading_level(None) is None


def test_docx_parse_emits_headings_with_usable_offsets():
    d = DocxDocument()
    d.add_heading("Benefits", level=1)
    d.add_paragraph("Benefits are reviewed annually.")
    d.add_heading("Parental Leave", level=2)
    d.add_paragraph("Up to 12 weeks.")
    buf = io.BytesIO()
    d.save(buf)

    doc = parse_document(buf.getvalue(), "", "handbook.docx")
    assert [(h.level, h.title) for h in doc.headings] == [
        (1, "Benefits"),
        (2, "Parental Leave"),
    ]
    for h in doc.headings:
        assert doc.text[h.char_start : h.char_end] == h.title


def test_docx_text_is_unchanged_by_the_offset_rewrite():
    """The paragraph-cursor rewrite must emit byte-identical text to the old
    "\\n".join(...) — otherwise every stored citation offset shifts."""
    d = DocxDocument()
    d.add_paragraph("One.")
    d.add_paragraph("")
    d.add_paragraph("Three.")
    buf = io.BytesIO()
    d.save(buf)
    doc = parse_document(buf.getvalue(), "", "d.docx")
    assert doc.text == "One.\n\nThree."


# --- pdf: outline (TOC) path -------------------------------------------------


def test_pdf_toc_maps_titles_to_offsets_across_a_line_break():
    # The extracted text wraps the title; the TOC does not. The compact-match
    # lookup has to bridge that.
    text = "Parental\nLeave\nbody text here"
    page_spans = [(1, 0, len(text))]
    hs = headings_from_pdf_toc([[1, "Parental Leave", 1]], text, page_spans)
    assert len(hs) == 1
    assert text[hs[0].char_start : hs[0].char_end] == "Parental\nLeave"


def test_pdf_toc_unfindable_title_anchors_at_page_start_not_dropped():
    text = "completely different text"
    hs = headings_from_pdf_toc([[1, "Missing Title", 1]], text, [(1, 0, len(text))])
    assert len(hs) == 1  # structure is still correct even if the offset isn't
    assert hs[0].char_start == 0


def test_pdf_toc_entry_on_an_unknown_page_is_skipped():
    hs = headings_from_pdf_toc([[1, "Ghost", 9]], "text", [(1, 0, 4)])
    assert hs == []


def test_pdf_with_real_outline_uses_it():
    doc = fitz.open()
    for _ in range(2):
        page = doc.new_page()
        page.insert_text((40, 60), "Some body text on the page.", fontsize=11)
    doc.set_toc([[1, "Chapter One", 1], [1, "Chapter Two", 2]])
    data = doc.tobytes()
    doc.close()

    parsed = parse_document(data, "application/pdf", "book.pdf")
    assert [h.title for h in parsed.headings] == ["Chapter One", "Chapter Two"]


# --- pdf: font heuristic fallback -------------------------------------------


def _font_pdf() -> bytes:
    """A PDF with no outline: one 20pt title, one 14pt subhead, 10pt body."""
    doc = fitz.open()
    page = doc.new_page(width=400, height=500)
    page.insert_text((40, 60), "Employee Handbook", fontsize=20)
    page.insert_text((40, 100), "This is ordinary body text that runs on.", fontsize=10)
    page.insert_text((40, 130), "More ordinary body text at the same size.", fontsize=10)
    page.insert_text((40, 170), "2.1 Parental Leave", fontsize=14)
    page.insert_text((40, 200), "Body text under the subheading here.", fontsize=10)
    page.insert_text((40, 230), "Yet more body text to weight the mode.", fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def test_pdf_font_heuristic_finds_sizes_and_orders_levels():
    parsed = parse_document(_font_pdf(), "application/pdf", "no-toc.pdf")
    found = {h.title: h.level for h in parsed.headings}
    assert "Employee Handbook" in found
    assert "2.1 Parental Leave" in found
    # Largest font is the shallowest level.
    assert found["Employee Handbook"] < found["2.1 Parental Leave"]
    # Body text never becomes a heading.
    assert not any("ordinary body text" in h.title for h in parsed.headings)


def test_pdf_font_heuristic_numbering_sets_depth():
    parsed = parse_document(_font_pdf(), "application/pdf", "no-toc.pdf")
    numbered = [h for h in parsed.headings if h.title.startswith("2.1 ")]
    assert numbered and numbered[0].level == 2  # "2.1" -> depth 2, from the numbering


def test_pdf_font_heuristic_offsets_round_trip():
    parsed = parse_document(_font_pdf(), "application/pdf", "no-toc.pdf")
    for h in parsed.headings:
        assert " ".join(parsed.text[h.char_start : h.char_end].split()) == h.title


def test_pdf_font_heuristic_rejects_long_lines_in_a_big_font():
    doc = fitz.open()
    page = doc.new_page(width=900, height=400)
    long_line = "This is a very long pull quote set in a larger font size " * 3
    page.insert_text((20, 60), long_line, fontsize=18)
    for i in range(6):
        page.insert_text((20, 120 + i * 25), "Regular body copy line here.", fontsize=10)
    data = doc.tobytes()
    doc.close()

    parsed = parse_document(data, "application/pdf", "quote.pdf")
    assert not any(len(h.title) > 120 for h in parsed.headings)


def test_pdf_uniform_font_yields_no_headings():
    """Nothing stands out -> no structure claimed. The synthetic root in
    build_sections covers this case; inventing headings would be worse."""
    doc = fitz.open()
    page = doc.new_page()
    for i in range(8):
        page.insert_text((40, 60 + i * 25), f"Uniform line number {i} here.", fontsize=11)
    data = doc.tobytes()
    doc.close()
    parsed = parse_document(data, "application/pdf", "flat.pdf")
    assert parsed.headings == []


def test_font_headings_empty_without_spans():
    assert headings_from_pdf_fonts([], "some text") == []
