"""Unit tests for query-time section expansion (`app/rag/expand.py`).

Pure — `queries.get_extracted_texts` is monkeypatched, so no DB.

The single most important assertion in this file is
`test_citation_fields_are_never_mutated`: expansion changes what the *LLM reads*
and must never change what a *citation points at*. If that ever regresses, every
highlight silently widens to a section-sized blob and the product's core promise
breaks — which is exactly what textbook auto-merging retrieval does, and exactly
what this module exists to avoid.
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.rag import expand as expand_mod
from app.rag.expand import expand_to_sections

DOC_ID = "11111111-1111-1111-1111-111111111111"

# A document with a small section (fits the cap) and a large one (doesn't).
SMALL_SECTION = "## Parental Leave\n\nUp to twelve weeks of paid leave.\n\n"
BIG_SECTION = "## Expenses\n\n" + ("Expense policy sentence. " * 200)
TEXT = SMALL_SECTION + BIG_SECTION
SMALL = (0, len(SMALL_SECTION))
BIG = (len(SMALL_SECTION), len(TEXT))


@pytest.fixture(autouse=True)
def _stub_texts(monkeypatch):
    async def fake(_org_id, _document_ids):
        return {DOC_ID: TEXT}

    monkeypatch.setattr(expand_mod.queries, "get_extracted_texts", fake)


@pytest.fixture(autouse=True)
def _restore_settings():
    keep = (
        settings.expand_to_section,
        settings.expand_max_chars,
        settings.context_max_chars,
    )
    yield
    (
        settings.expand_to_section,
        settings.expand_max_chars,
        settings.context_max_chars,
    ) = keep


def _chunk(section_id, bounds, start, end, **extra):
    return {
        "id": extra.get("id", f"c{start}"),
        "document_id": DOC_ID,
        "page": 1,
        "char_start": start,
        "char_end": end,
        "content": TEXT[start:end],
        "bbox": extra.get("bbox"),
        "filename": "handbook.md",
        "score": 0.5,
        "section_id": section_id,
        "section_char_start": bounds[0] if bounds else None,
        "section_char_end": bounds[1] if bounds else None,
        "section_path": "handbook.md › Benefits › Parental Leave",
    }


async def test_single_chunk_expands_to_its_whole_section():
    c = _chunk("s1", SMALL, 20, 40)
    out = await expand_to_sections("org", [c])
    assert len(out) == 1
    assert out[0]["passage_text"] == TEXT[SMALL[0] : SMALL[1]].strip()
    # The LLM sees more than the chunk did.
    assert len(out[0]["passage_text"]) > len(c["content"])


async def test_two_chunks_in_one_small_section_merge_into_one_passage():
    a = _chunk("s1", SMALL, 20, 30, id="a")
    b = _chunk("s1", SMALL, 35, 50, id="b")
    out = await expand_to_sections("org", [a, b])
    assert len(out) == 1  # merged, not two overlapping windows of the same text
    assert out[0]["passage_text"] == TEXT[SMALL[0] : SMALL[1]].strip()


async def test_merge_does_not_fire_above_the_per_passage_cap():
    """The cap LlamaIndex's ratio rule lacks. Two hits in one *large* section
    must stay two bounded passages, not become a whole chapter."""
    settings.expand_max_chars = 800
    a = _chunk("s2", BIG, BIG[0] + 50, BIG[0] + 100, id="a")
    b = _chunk("s2", BIG, BIG[0] + 3000, BIG[0] + 3050, id="b")
    out = await expand_to_sections("org", [a, b])
    assert len(out) == 2
    for p in out:
        assert len(p["passage_text"]) <= settings.expand_max_chars


async def test_oversized_section_expands_around_the_chunk_within_the_cap():
    settings.expand_max_chars = 600
    c = _chunk("s2", BIG, BIG[0] + 2000, BIG[0] + 2060)
    out = await expand_to_sections("org", [c])
    passage = out[0]["passage_text"]
    assert len(passage) <= 600
    assert c["content"].strip() in passage  # the evidence is still in there
    # And it stays inside its own section — never bleeds into the neighbour.
    assert "Parental Leave" not in passage


async def test_citation_fields_are_never_mutated():
    """The load-bearing guarantee: expansion must not touch what a citation
    points at, or every highlight becomes a section-sized blob."""
    bbox = [{"page": 1, "rect": [1.0, 2.0, 3.0, 4.0]}]
    c = _chunk("s1", SMALL, 20, 40, bbox=bbox)
    before = (c["char_start"], c["char_end"], c["page"], c["content"], c["bbox"])
    out = await expand_to_sections("org", [c])
    after = (
        out[0]["char_start"],
        out[0]["char_end"],
        out[0]["page"],
        out[0]["content"],
        out[0]["bbox"],
    )
    assert before == after
    assert out[0]["bbox"] is bbox  # not even re-wrapped


async def test_chunk_without_a_section_passes_through_unchanged():
    """Flat-strategy and pre-0013 chunks must still answer questions."""
    c = _chunk(None, None, 20, 40)
    out = await expand_to_sections("org", [c])
    assert out[0]["passage_text"] == c["content"]


async def test_total_context_cap_drops_the_weakest_tail():
    settings.context_max_chars = 120
    chunks = [
        _chunk("s1", SMALL, 20, 40, id="a"),
        _chunk(None, None, 60, 100, id="b"),
        _chunk(None, None, 100, 140, id="c"),
    ]
    out = await expand_to_sections("org", chunks)
    assert len(out) < len(chunks)
    assert out[0]["id"] == "a"  # relevance order preserved; the tail is shed


async def test_one_oversized_passage_is_still_kept():
    """Budget smaller than a single passage must not return zero passages —
    that would turn a good retrieval into "I don't know"."""
    settings.context_max_chars = 5
    out = await expand_to_sections("org", [_chunk("s1", SMALL, 20, 40)])
    assert len(out) == 1


async def test_disabled_setting_is_a_pass_through():
    settings.expand_to_section = False
    c = _chunk("s1", SMALL, 20, 40)
    out = await expand_to_sections("org", [c])
    assert out[0]["passage_text"] == c["content"]


async def test_lookup_failure_degrades_to_bare_chunks(monkeypatch):
    async def boom(_org_id, _ids):
        raise RuntimeError("db down")

    monkeypatch.setattr(expand_mod.queries, "get_extracted_texts", boom)
    c = _chunk("s1", SMALL, 20, 40)
    out = await expand_to_sections("org", [c])
    assert out[0]["passage_text"] == c["content"]  # never fails the query


async def test_empty_input_is_a_no_op():
    assert await expand_to_sections("org", []) == []
