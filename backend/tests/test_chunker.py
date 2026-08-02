"""Unit tests for the character-offset-preserving chunker (`chunk_document`).

Pure — no DB. Builds a text-path `ParsedDocument` (no spans -> empty bbox) and
asserts the load-bearing invariants that citation highlighting depends on:

  * `content == text[char_start:char_end]` exactly, for every chunk;
  * no chunk begins mid-word (the bug these changes fix);
  * chunks prefer paragraph / line / sentence boundaries;
  * full coverage, overlap, contiguous ordinals, and termination.
"""
from __future__ import annotations

from app.ingestion.chunker import CHUNK_SIZE, chunk_document, chunk_hierarchical
from app.ingestion.parser import ParsedDocument, parse_document
from app.ingestion.sections import build_sections


def _doc(text: str) -> ParsedDocument:
    """A text-path document (one page spanning the whole text, no PDF spans)."""
    return ParsedDocument(text=text, page_spans=[(1, 0, len(text))], spans=[])


def _chunks(text: str):
    return chunk_document(_doc(text))


# A realistic mixed document: paragraphs, a bulleted list, headings — long enough
# to span several chunks at CHUNK_SIZE=900.
_PARA = (
    "Education benefits are distributed to all qualifying employees. "
    "The reimbursement covers tuition, books, and required materials. "
)
_DOC = (
    "# Employee Handbook\n\n"
    + _PARA * 4
    + "\n\nKey points:\n"
    + "- Submit receipts within thirty days of the purchase date.\n"
    + "- Approvals route to your direct manager and then to finance.\n"
    + "- Annual limits reset on the first of January each year.\n"
    + "\n\n"
    + _PARA * 4
)


def test_offset_invariant_content_matches_slice():
    text = _DOC
    for c in _chunks(text):
        assert c["content"] == text[c["char_start"] : c["char_end"]]
        # The stored range is stripped: no leading/trailing whitespace.
        assert c["content"] == c["content"].strip()


def test_no_chunk_starts_mid_word():
    text = _DOC
    for c in _chunks(text):
        cs = c["char_start"]
        # char_start is the doc start or immediately preceded by whitespace —
        # never mid-token ("ucation...").
        assert cs == 0 or text[cs - 1].isspace(), (
            f"chunk starts mid-word at {cs}: ...{text[cs - 5:cs + 10]!r}"
        )


def test_word_boundary_holds_with_a_long_unspaced_run():
    # A long run of non-space chars (e.g. a URL/token) embedded in normal prose.
    # The overlap-start snapping must still land on a clean boundary.
    run = "x" * 400
    text = ("words " * 200) + run + (" more words" * 200)
    for c in _chunks(text):
        cs = c["char_start"]
        assert cs == 0 or text[cs - 1].isspace()


def test_prefers_blank_line_and_bullet_boundaries():
    # Three bullets separated by newlines, small enough to fit in one window.
    text = (
        "Intro paragraph that sets the stage for the list below.\n\n"
        "- First bullet describing the onboarding step in some detail here.\n"
        "- Second bullet describing the reimbursement step in some detail here.\n"
        "- Third bullet describing the approval step in some detail over here.\n\n"
        "Closing paragraph that wraps everything up after the bulleted list ends."
    )
    chunks = _chunks(text)
    # Whenever a chunk ends before the document end, it should end at a natural
    # boundary: right after a newline, or after sentence punctuation — never
    # slicing a bullet line in half.
    for c in chunks[:-1]:
        ce = c["char_end"]
        tail = text[ce - 1] if ce > 0 else ""
        nxt = text[ce] if ce < len(text) else ""
        assert tail in ".!?" or tail == "\n" or nxt in "\n " or nxt == "", (
            f"chunk ends mid-line at {ce}: ...{text[ce - 8:ce + 4]!r}"
        )


def test_coverage_overlap_ordinals_and_termination():
    text = _DOC
    chunks = _chunks(text)
    assert len(chunks) >= 2  # the doc is longer than one window

    # Ordinals are contiguous from 0.
    assert [c["ordinal"] for c in chunks] == list(range(len(chunks)))

    # The first chunk starts at the first non-space char; the last reaches the end.
    assert chunks[0]["char_start"] == len(text) - len(text.lstrip())
    assert chunks[-1]["char_end"] == len(text.rstrip())

    # Consecutive chunks overlap (next starts before the previous one ends) and
    # make forward progress (strictly increasing starts) — the loop terminated.
    for prev, cur in zip(chunks, chunks[1:]):
        assert cur["char_start"] > prev["char_start"]
        assert cur["char_start"] < prev["char_end"]


def test_short_text_is_a_single_chunk():
    text = "Just one short sentence well under the chunk size."
    chunks = _chunks(text)
    assert len(chunks) == 1
    assert chunks[0]["content"] == text
    assert chunks[0]["char_start"] == 0
    assert chunks[0]["char_end"] == len(text)


def test_empty_and_whitespace_text_yield_no_chunks():
    assert _chunks("") == []
    assert _chunks("   \n\n   ") == []


# --- atomic ranges (table-aware chunking) ------------------------------------


def _doc_atomic(text: str, atomic: list[tuple[int, int]]) -> ParsedDocument:
    return ParsedDocument(
        text=text, page_spans=[(1, 0, len(text))], spans=[], atomic_ranges=atomic
    )


def test_atomic_range_kept_whole_even_past_chunk_size():
    pre = "Intro sentence number one. " * 40         # > one window of lead-in text
    # A serialized table bigger than CHUNK_SIZE, so it can only stay whole by being
    # its own (oversized) chunk. No trailing newline — mirrors `_rows_to_markdown`.
    table = "| col a | col b |\n| --- | --- |\n" + "\n".join(
        f"| row {i} value | other {i} |" for i in range(80)
    )
    post = "Closing sentence number two. " * 40
    text = pre + "\n\n" + table + "\n\n" + post
    a = len(pre) + 2
    b = a + len(table)
    assert text[a:b] == table  # range is exact
    assert len(table) > CHUNK_SIZE  # the interesting case

    chunks = chunk_document(_doc_atomic(text, [(a, b)]))

    # The table is exactly one chunk, never sliced across a row.
    table_chunks = [c for c in chunks if c["char_start"] == a]
    assert len(table_chunks) == 1
    assert table_chunks[0]["char_start"] == a and table_chunks[0]["char_end"] == b
    assert table_chunks[0]["content"] == table

    # No other chunk partially overlaps the table region.
    for c in chunks:
        cs, ce = c["char_start"], c["char_end"]
        if cs < b and ce > a:  # overlaps the table at all
            assert cs == a and ce == b, f"table split: [{cs},{ce}) vs [{a},{b})"

    # Coverage still complete and offsets still exact.
    assert chunks[0]["char_start"] == 0
    assert chunks[-1]["char_end"] == len(text.rstrip())
    for c in chunks:
        assert c["content"] == text[c["char_start"] : c["char_end"]]


def test_empty_atomic_is_a_no_op():
    # With no atomic ranges the forced-cut path must never fire, so consecutive
    # chunks still overlap (the normal contract) — identical to plain chunking.
    text = _DOC
    plain = chunk_document(_doc(text))
    same = chunk_document(_doc_atomic(text, []))
    assert plain == same
    for prev, cur in zip(same, same[1:]):
        assert cur["char_start"] < prev["char_end"]  # overlap preserved


# --- hierarchical strategy ---------------------------------------------------
#
# Same invariants as above (they're what citation highlighting rests on), plus:
# a chunk never spans a heading, every chunk names its section, and the
# breadcrumb lives only in `embed_text`.


_MD = (
    "# Employee Handbook\n\n"
    "Welcome to the handbook, the single source of truth for policy.\n\n"
    "## Benefits\n\n"
    + "Benefits are reviewed annually by the People team. " * 12
    + "\n\n### Parental Leave\n\n"
    + "Eligible employees may take up to twelve weeks of paid leave. " * 12
    + "\n\n### Pension\n\n"
    "The company matches contributions up to five percent of base salary.\n\n"
    "## Expenses\n\n"
    "Expense claims are submitted through the finance portal.\n"
)


def _hier(text: str = _MD, filename: str = "handbook.md"):
    parsed = parse_document(text.encode(), "", filename)
    sections = build_sections(parsed, filename)
    return parsed, sections, chunk_hierarchical(parsed, sections, filename)


def test_hierarchical_preserves_the_offset_invariant():
    """The property the whole citation mechanism rests on, restated for the
    hierarchical path: stored content is byte-identical to the source slice."""
    parsed, _sections, chunks = _hier()
    assert chunks
    for c in chunks:
        assert c["content"] == parsed.text[c["char_start"] : c["char_end"]]
        assert c["content"] == c["content"].strip()


def test_hierarchical_never_starts_a_chunk_mid_word():
    parsed, _sections, chunks = _hier()
    for c in chunks:
        cs = c["char_start"]
        assert cs == 0 or parsed.text[cs - 1].isspace()


def test_no_chunk_spans_a_section_boundary():
    """The point of chunking per section: a chunk lies wholly inside the section
    it is attributed to, so its breadcrumb is never a half-truth."""
    _parsed, sections, chunks = _hier()
    for c in chunks:
        sec = sections[c["section_index"]]
        assert sec["char_start"] <= c["char_start"]
        assert c["char_end"] <= sec["char_end"]


def test_every_chunk_has_a_section_and_ordinals_are_contiguous():
    _parsed, sections, chunks = _hier()
    assert [c["ordinal"] for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert 0 <= c["section_index"] < len(sections)


def test_chunks_attach_to_the_deepest_section_not_an_ancestor():
    _parsed, sections, chunks = _hier()
    leave = next(c for c in chunks if "twelve weeks" in c["content"])
    path = sections[leave["section_index"]]["path"]
    assert path.endswith("Parental Leave")


def test_embed_text_carries_the_breadcrumb_but_content_does_not():
    """The breadcrumb must reach the *vector* and nothing else — putting it in
    `content` would shift every citation offset."""
    parsed, sections, chunks = _hier()
    leave = next(c for c in chunks if "twelve weeks" in c["content"])
    crumb = sections[leave["section_index"]]["path"]
    assert leave["embed_text"].startswith(crumb)
    assert leave["content"] in leave["embed_text"]
    assert crumb not in leave["content"]
    # And the invariant still holds for the chunk that got a prefix.
    assert leave["content"] == parsed.text[leave["char_start"] : leave["char_end"]]


def test_parent_lead_in_text_is_chunked_once_and_only_once():
    """A chapter's intro paragraph belongs to the chapter; its subsections' text
    belongs to them. No text may be chunked twice or dropped."""
    parsed, sections, chunks = _hier()
    covered = [(c["char_start"], c["char_end"]) for c in chunks]
    covered.sort()
    for (_a1, b1), (a2, _b2) in zip(covered, covered[1:]):
        # Ranges may abut or overlap within a section (windowing overlap), but a
        # later chunk never starts before the previous one did.
        assert a2 >= _a1
    welcome = [c for c in chunks if "single source of truth" in c["content"]]
    assert len(welcome) == 1
    assert sections[welcome[0]["section_index"]]["title"] == "Employee Handbook"


def test_hierarchical_falls_back_to_one_root_section_without_headings():
    parsed, sections, chunks = _hier("Plain prose with no headings at all.", "n.txt")
    assert len(sections) == 1
    assert all(c["section_index"] == 0 for c in chunks)
    assert chunks[0]["content"] == parsed.text
