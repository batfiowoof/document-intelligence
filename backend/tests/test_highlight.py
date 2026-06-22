"""Unit tests for citation highlight narrowing (`narrow_to_sentence`).

Pure — no DB. Each test builds a chunk whose `content` sits at a known
`char_start` and asserts the resulting `[char_start, char_end)` span is a
coherent, bounded unit: never the whole chunk, never a bare word.
"""
from __future__ import annotations

from app.rag.highlight import narrow_to_sentence


def _chunk(content: str, base: int = 100) -> dict:
    """A minimal chunk dict as produced by search_chunks (text doc, no bbox)."""
    return {"content": content, "char_start": base, "char_end": base + len(content)}


def _span(chunk: dict, content: str, base: int = 100) -> str:
    """The exact text the highlight would cover, sliced back out of content."""
    return content[chunk["char_start"] - base : chunk["char_end"] - base]


def test_narrows_to_single_sentence_not_whole_chunk():
    content = (
        "The capital of France is Paris, a major European city. "
        "The Eiffel Tower was completed in 1889 and stands 330 metres tall. "
        "Bread and cheese are popular staples across the region."
    )
    chunk = _chunk(content)
    narrow_to_sentence("How tall is the Eiffel Tower?", chunk)

    span = _span(chunk, content)
    assert "Eiffel Tower" in span and "330 metres" in span
    # Bounded to its sentence, not the whole block.
    assert "capital of France" not in span
    assert len(span) < len(content) / 2


def test_single_shared_keyword_keeps_whole_sentence_not_bare_word():
    content = (
        "Onboarding covers accounts and access. "
        "The reimbursement policy requires receipts for any expense over fifty dollars. "
        "Holidays follow the national calendar."
    )
    chunk = _chunk(content)
    # Only "reimbursement" overlaps — the old first->last-keyword span collapsed
    # to that one word. We now keep the whole sentence.
    narrow_to_sentence("What is the reimbursement rule?", chunk)

    span = _span(chunk, content)
    assert span == "The reimbursement policy requires receipts for any expense over fifty dollars."


def test_unsegmentable_runon_uses_window_not_whole_chunk():
    # ~900 chars, no .!? and no newlines — the old code left this whole.
    filler = " ".join(f"token{i}" for i in range(120))
    content = f"{filler} the quarterly revenue figure reached four million dollars {filler}"
    chunk = _chunk(content)
    narrow_to_sentence("What was the quarterly revenue?", chunk)

    span = _span(chunk, content)
    assert "quarterly revenue" in span
    assert len(span) < len(content)  # window fired, not the whole chunk


def test_no_overlap_leaves_chunk_unchanged():
    content = "Alpha beta gamma. Delta epsilon zeta. Eta theta iota."
    chunk = _chunk(content)
    narrow_to_sentence("completely unrelated query terms", chunk)

    # Fail-safe: untouched, still chunk-granular.
    assert chunk["char_start"] == 100
    assert chunk["char_end"] == 100 + len(content)


# --- PDF path: multi-line (wrap) merge ---------------------------------------
# A PDF chunk carries per-physical-line bbox rects (the chunker emits one rect per
# line, with the absolute char range [cs, ce) the line covers — the `\n` between
# lines is not part of any rect). Its presence is what switches narrowing to the
# wrap-aware segmentation.


def _pdf_chunk(lines: list[str], base: int = 0) -> dict:
    """A PDF-style chunk: lines joined by `\\n`, one bbox rect per physical line."""
    content = "\n".join(lines)
    rects: list[dict] = []
    pos = base
    for i, ln in enumerate(lines):
        rects.append(
            {"page": 1, "rect": [10.0, 10.0 * i, 200.0, 10.0 * i + 8.0],
             "cs": pos, "ce": pos + len(ln)}
        )
        pos += len(ln) + 1  # skip the joining "\n"
    return {
        "content": content,
        "char_start": base,
        "char_end": base + len(content),
        "bbox": rects,
    }


_WRAPPED_LINES = [
    "Annual revenue grew steadily over the",   # sentence wraps across these
    "fiscal year to four million dollars.",    # two physical lines
    "- Marketing spend rose twelve percent.",  # bullet 1
    "- Headcount increased by forty people.",  # bullet 2
]


def test_pdf_wrapped_sentence_highlights_all_wrapped_lines():
    chunk = _pdf_chunk(_WRAPPED_LINES)
    narrow_to_sentence("What was the annual revenue?", chunk)

    span = chunk["content"][chunk["char_start"] : chunk["char_end"]]
    # Covers both wrapped physical lines of the one sentence — including the wrap
    # newline between them (regression: used to stop at the first visual line).
    assert "Annual revenue" in span and "four million dollars." in span
    assert "\n" in span
    # The following bullet is a hard boundary — not swept into the sentence.
    assert "Marketing" not in span
    # bbox clipped to exactly the two wrapped lines, not the bullets.
    assert len(chunk["bbox"]) == 2


def test_pdf_bullets_are_not_merged_into_one_sentence():
    chunk = _pdf_chunk(_WRAPPED_LINES)
    narrow_to_sentence("How much did marketing spend rise?", chunk)

    span = chunk["content"][chunk["char_start"] : chunk["char_end"]]
    # The list-item `\n` stays a hard boundary, so a bullet highlights on its own.
    assert span == "- Marketing spend rose twelve percent."
    assert len(chunk["bbox"]) == 1


def test_table_chunk_is_not_narrowed():
    # A table chunk is one synthetic rect flagged `table`; narrowing must be a no-op
    # so the whole-table highlight survives (rows don't map linearly onto one rect).
    md = "| Quarter | Revenue |\n| --- | --- |\n| Q1 | 100 |\n| Q2 | 200 |"
    chunk = {
        "content": md,
        "char_start": 50,
        "char_end": 50 + len(md),
        "bbox": [
            {"page": 1, "rect": [10.0, 20.0, 300.0, 120.0],
             "cs": 50, "ce": 50 + len(md), "table": True}
        ],
    }
    narrow_to_sentence("What was Q2 revenue?", chunk)

    assert chunk["char_start"] == 50
    assert chunk["char_end"] == 50 + len(md)
    assert chunk["bbox"] == [
        {"page": 1, "rect": [10.0, 20.0, 300.0, 120.0],
         "cs": 50, "ce": 50 + len(md), "table": True}
    ]


def test_text_path_newlines_still_segment_per_line():
    # No bbox => text path => the wrap-softening must NOT run, so each newline-
    # delimited line stays its own segment (docx/md/csv behaviour is unchanged).
    content = "Alpha line about cats\nBeta line about dogs\nGamma line about birds"
    chunk = {"content": content, "char_start": 0, "char_end": len(content)}
    narrow_to_sentence("Tell me about dogs", chunk)

    span = content[chunk["char_start"] : chunk["char_end"]]
    assert span == "Beta line about dogs"
