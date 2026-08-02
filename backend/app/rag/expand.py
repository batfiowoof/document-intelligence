"""Small-to-big: give the LLM the section, keep the citation on the chunk.

Retrieval works best on small chunks — a 600-char vector is a sharp point, a
1800-char one is a blurry average of several ideas. Synthesis works best on large
ones — the model needs the surrounding argument, not a window that starts
mid-thought. The standard fix (LangChain's ParentDocumentRetriever, LlamaIndex's
AutoMergingRetriever) is to retrieve children and *return the parent*.

That exact move would break this product. A citation here is a highlight: the
frontend resolves `[n]` to the cited chunk's char range and draws a box around
it. Return the parent and every highlight becomes a page-sized blob.

So this module splits the two. It produces a `passage_text` — the expanded,
section-level text the LLM reads — and **leaves `char_start`, `char_end`, `page`
and `bbox` untouched**, so the citation still points at the precise child range.
The expansion is possible without a parent table or duplicate embeddings because
`documents.extracted_text` already holds the full text in Postgres: a "parent" is
just a slice of it, computed at prompt-build time.

Two rules, and the second is the one the literature usually omits:

  merge   ≥2 retrieved chunks in the same section -> emit the section once,
          instead of two overlapping windows of it.
  cap     never emit more than `expand_max_chars` for one passage, or
          `context_max_chars` in total. LlamaIndex's `simple_ratio_thresh` has no
          absolute cap, which is how auto-merging cascades into handing the model
          a whole chapter. On a 7B at num_ctx=8192, burying the evidence in the
          middle of a huge passage costs more accuracy than the added context buys.
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.config import settings
from app.db import queries

logger = logging.getLogger(__name__)


async def expand_to_sections(
    org_id: str, chunks: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Attach `passage_text` to each chunk, merging siblings within a section.

    Returns the passages to show the LLM, in the input's relevance order. May be
    shorter than the input: merged siblings collapse to one entry, and the total
    context cap can drop the weakest tail. Chunks with no section (flat strategy,
    or pre-0013 rows) pass through with `passage_text = content`.

    Never mutates the citation fields. Any failure degrades to the bare chunks —
    an expansion problem must not fail a query.
    """
    if not chunks:
        return chunks
    if not settings.expand_to_section:
        for c in chunks:
            c["passage_text"] = c["content"]
        return _cap_total(chunks)

    try:
        texts = await queries.get_extracted_texts(
            org_id, sorted({str(c["document_id"]) for c in chunks})
        )
    except Exception:  # noqa: BLE001
        logger.warning("Section expansion lookup failed; using bare chunks", exc_info=True)
        for c in chunks:
            c["passage_text"] = c["content"]
        return _cap_total(chunks)

    # How many retrieved chunks sit in each section — the merge signal.
    per_section: dict[Any, int] = {}
    for c in chunks:
        sid = c.get("section_id")
        if sid is not None:
            per_section[sid] = per_section.get(sid, 0) + 1

    out: list[dict[str, Any]] = []
    merged_sections: set[Any] = set()
    for c in chunks:
        text = texts.get(str(c["document_id"]), "")
        sid = c.get("section_id")
        sec_start, sec_end = c.get("section_char_start"), c.get("section_char_end")
        has_section = (
            sid is not None
            and text
            and isinstance(sec_start, int)
            and isinstance(sec_end, int)
            and sec_end > sec_start
        )

        if not has_section:
            c["passage_text"] = c["content"]
            out.append(c)
            continue

        section_len = sec_end - sec_start
        fits_whole = section_len <= settings.expand_max_chars

        if per_section.get(sid, 0) >= 2 and fits_whole:
            # Merge: the section is small enough to show once in full, and more
            # than one retrieved chunk lives in it. Emitting it per-chunk would
            # repeat near-identical text and waste the context budget.
            if sid in merged_sections:
                continue
            merged_sections.add(sid)
            c["passage_text"] = text[sec_start:sec_end].strip()
        elif fits_whole:
            c["passage_text"] = text[sec_start:sec_end].strip()
        else:
            # Section too big to show whole: widen the chunk toward the section
            # bounds up to the cap, snapped to paragraph edges so the passage
            # doesn't begin mid-sentence.
            lo, hi = _widen(
                text,
                c["char_start"],
                c["char_end"],
                sec_start,
                sec_end,
                settings.expand_max_chars,
            )
            c["passage_text"] = text[lo:hi].strip()
        if not c["passage_text"]:
            c["passage_text"] = c["content"]
        out.append(c)

    return _cap_total(out)


def _widen(
    text: str,
    lo: int,
    hi: int,
    sec_start: int,
    sec_end: int,
    max_chars: int,
) -> tuple[int, int]:
    """Grow `[lo, hi)` toward the section bounds, capped, snapped to paragraphs.

    Budget is split evenly before/after so the chunk stays roughly centred, then
    each edge is pulled to the nearest blank line inside the widened window — a
    passage that starts at a paragraph break reads as a unit, one that starts
    mid-sentence reads as a fragment.
    """
    room = max_chars - (hi - lo)
    if room <= 0:
        return lo, hi
    half = room // 2
    new_lo = max(sec_start, lo - half)
    new_hi = min(sec_end, hi + (room - (lo - new_lo)))

    para = text.rfind("\n\n", new_lo, lo)
    if para != -1:
        new_lo = para + 2
    para = text.find("\n\n", hi, new_hi)
    if para != -1:
        new_hi = para
    return new_lo, max(new_hi, hi)


def _cap_total(passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the weakest tail once the context budget is spent.

    Passages arrive in relevance order, so truncating the tail sheds the least
    useful text. A single passage that alone exceeds the budget is still kept —
    trimming it would be worse than a slightly over-budget prompt, and the
    per-passage cap already bounds it.
    """
    budget = settings.context_max_chars
    kept: list[dict[str, Any]] = []
    used = 0
    for p in passages:
        size = len(p.get("passage_text") or p["content"])
        if kept and used + size > budget:
            break
        kept.append(p)
        used += size
    return kept
