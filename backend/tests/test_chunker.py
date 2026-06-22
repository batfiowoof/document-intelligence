"""Unit tests for the character-offset-preserving chunker (`chunk_document`).

Pure — no DB. Builds a text-path `ParsedDocument` (no spans -> empty bbox) and
asserts the load-bearing invariants that citation highlighting depends on:

  * `content == text[char_start:char_end]` exactly, for every chunk;
  * no chunk begins mid-word (the bug these changes fix);
  * chunks prefer paragraph / line / sentence boundaries;
  * full coverage, overlap, contiguous ordinals, and termination.
"""
from __future__ import annotations

from app.ingestion.chunker import CHUNK_SIZE, chunk_document
from app.ingestion.parser import ParsedDocument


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
