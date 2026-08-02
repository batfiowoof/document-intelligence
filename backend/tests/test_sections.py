"""Unit tests for the section tree (`app/ingestion/sections.py`).

Pure — no DB. The properties that matter downstream:

  * a parent always precedes its children (insert_sections resolves
    `parent_index` positionally and would otherwise wire a dangling FK);
  * `[char_start, char_end)` nest — a child's range lies inside its parent's, and
    a section ends where the next same-or-shallower heading begins;
  * there is *always* at least one section, so no caller needs a flat-document
    branch.
"""
from __future__ import annotations

from app.ingestion.headings import Heading
from app.ingestion.parser import ParsedDocument
from app.ingestion.sections import (
    PATH_SEP,
    build_sections,
    section_index_for_offset,
)


def _doc(text: str, headings: list[Heading]) -> ParsedDocument:
    return ParsedDocument(
        text=text, page_spans=[(1, 0, len(text))], headings=headings
    )


def _h(start: int, level: int, title: str, page: int = 1) -> Heading:
    return Heading(
        char_start=start,
        char_end=start + len(title),
        level=level,
        title=title,
        page=page,
    )


# --- the no-structure case ---------------------------------------------------


def test_document_without_headings_gets_one_synthetic_root():
    text = "Just some prose with no structure at all."
    secs = build_sections(_doc(text, []), "notes.txt")
    assert len(secs) == 1
    root = secs[0]
    assert root["level"] == 0
    assert root["parent_index"] is None
    assert root["title"] == "notes.txt"
    assert (root["char_start"], root["char_end"]) == (0, len(text))


def test_empty_document_still_yields_a_root():
    secs = build_sections(_doc("", []), "empty.txt")
    assert len(secs) == 1
    assert secs[0]["char_start"] == secs[0]["char_end"] == 0


# --- nesting -----------------------------------------------------------------


def _nested():
    #        0        10          30            60           90
    text = "H1 TITLE\n" + "a" * 20 + "\nH2 TITLE\n" + "b" * 20 + "\nH3 TITLE\n" + "c" * 20
    h1 = _h(0, 1, "H1 TITLE")
    h2 = _h(text.index("H2 TITLE"), 2, "H2 TITLE")
    h3 = _h(text.index("H3 TITLE"), 3, "H3 TITLE")
    return text, build_sections(_doc(text, [h1, h2, h3]), "doc.md")


def test_parent_child_chain_and_paths():
    _text, secs = _nested()
    # [0] root, [1] H1, [2] H2, [3] H3
    assert [s["level"] for s in secs] == [0, 1, 2, 3]
    assert secs[1]["parent_index"] == 0
    assert secs[2]["parent_index"] == 1
    assert secs[3]["parent_index"] == 2
    assert secs[3]["path"] == PATH_SEP.join(
        ["doc.md", "H1 TITLE", "H2 TITLE", "H3 TITLE"]
    )


def test_parent_precedes_children_and_ordinals_are_contiguous():
    _text, secs = _nested()
    for i, s in enumerate(secs):
        assert s["ordinal"] == i
        if s["parent_index"] is not None:
            assert s["parent_index"] < i


def test_child_ranges_nest_inside_their_parents():
    _text, secs = _nested()
    for s in secs:
        if s["parent_index"] is None:
            continue
        p = secs[s["parent_index"]]
        assert p["char_start"] <= s["char_start"]
        assert s["char_end"] <= p["char_end"]


def test_sibling_closes_at_the_next_same_level_heading():
    text = "# A\naaa\n# B\nbbb"
    a = _h(0, 1, "# A")
    b = _h(text.index("# B"), 1, "# B")
    secs = build_sections(_doc(text, [a, b]), "d.md")
    sec_a = secs[1]
    assert sec_a["char_end"] == b.char_start  # ends exactly where B begins
    assert secs[2]["char_end"] == len(text)


def test_shallower_heading_closes_a_deeper_one():
    text = "H1\nx\nH2\ny\nH1b\nz"
    hs = [
        _h(0, 1, "H1"),
        _h(text.index("H2"), 2, "H2"),
        _h(text.index("H1b"), 1, "H1b"),
    ]
    secs = build_sections(_doc(text, hs), "d.md")
    h2 = next(s for s in secs if s["title"] == "H2")
    # H2 is closed by the *shallower* H1b, not left running to the end.
    assert h2["char_end"] == text.index("H1b")


# --- depth clamping ----------------------------------------------------------


def test_depth_beyond_max_folds_into_the_parent():
    text = "A\naa\nB\nbb\nC\ncc\nD\ndd"
    hs = [
        _h(0, 1, "A"),
        _h(text.index("B"), 2, "B"),
        _h(text.index("C"), 3, "C"),
        _h(text.index("D"), 4, "D"),  # deeper than max_depth
    ]
    secs = build_sections(_doc(text, hs), "d.md", max_depth=3)
    assert max(s["level"] for s in secs) == 3
    # D is clamped to level 3 and becomes a *sibling* of C, not its child —
    # so its body text still belongs to a section rather than falling out.
    d = next(s for s in secs if s["title"] == "D")
    c = next(s for s in secs if s["title"] == "C")
    assert d["level"] == 3
    assert d["parent_index"] == c["parent_index"]


# --- defensive input ---------------------------------------------------------


def test_headings_at_the_same_offset_are_deduped():
    text = "Shared start of the document text"
    hs = [_h(0, 1, "First"), _h(0, 2, "Second")]
    secs = build_sections(_doc(text, hs), "d.md")
    assert len([s for s in secs if s["level"] > 0]) == 1


def test_heading_outside_the_text_is_ignored():
    text = "short"
    secs = build_sections(_doc(text, [_h(999, 1, "Ghost")]), "d.md")
    assert len(secs) == 1  # root only


def test_titles_are_whitespace_normalized():
    text = "Wrapped\nTitle\nbody"
    h = Heading(char_start=0, char_end=13, level=1, title="Wrapped\n  Title", page=1)
    secs = build_sections(_doc(text, [h]), "d.md")
    assert secs[1]["title"] == "Wrapped Title"


# --- offset -> section lookup ------------------------------------------------


def test_section_index_for_offset_returns_the_deepest_match():
    text, secs = _nested()
    deep_offset = text.index("H3 TITLE") + 3
    idx = section_index_for_offset(secs, deep_offset)
    assert secs[idx]["title"] == "H3 TITLE"


def test_section_index_falls_back_to_the_root():
    secs = build_sections(_doc("plain text", []), "d.txt")
    assert section_index_for_offset(secs, 3) == 0
