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
