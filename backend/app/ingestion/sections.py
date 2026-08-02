"""Section tree — turns a flat list of headings into parent/child chapters.

A section is one heading plus everything under it, up to the next heading at the
same or a shallower level. Sections nest: "Benefits" (H1) contains "Leave" (H2)
contains "Parental Leave" (H3). Each child carries `parent_index`, and `path`
denormalizes the ancestor titles into a breadcrumb.

Two properties downstream code relies on:

1. **Bounds are in the same coordinate space as chunks** — `[char_start,
   char_end)` index `documents.extracted_text`, exactly like `chunks.char_start`.
   That is what lets retrieval expand a chunk to its enclosing section
   (app/rag/expand.py) and lets the outline UI jump to a section.
2. **There is always at least one section.** A document with no detected headings
   still gets a synthetic root spanning the whole text, so every chunk has a
   section and no caller needs a "flat document" branch.

Sections are returned in document order, and a parent always precedes its
children — `insert_sections` depends on that to resolve `parent_index` to a real
`parent_id` after the rows exist.
"""
from __future__ import annotations

from typing import Any

from app.ingestion.parser import ParsedDocument

# Breadcrumb separator. Also used when building the embedded-text prefix in the
# chunker, and rendered as-is in the UI.
PATH_SEP = " › "

# PDFs get noisy past three heading levels (see headings.py), and a deeper tree
# buys nothing for retrieval — an H4 is better treated as body text of its H3.
DEFAULT_MAX_DEPTH = 3


def build_sections(
    parsed: ParsedDocument,
    filename: str,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> list[dict[str, Any]]:
    """Build the ordered section list for a parsed document.

    Returns dicts with `parent_index` (a position in this same list, or None)
    rather than ids — the caller inserts the rows and then resolves positions to
    UUIDs.

    Headings deeper than `max_depth` are **folded into their parent** rather than
    dropped: their text stays part of the enclosing section's body, so no content
    ever falls outside a section.
    """
    text = parsed.text
    n = len(text)

    root: dict[str, Any] = {
        "parent_index": None,
        "level": 0,
        "ordinal": 0,
        "title": filename,
        "path": filename,
        "page": parsed.page_spans[0][0] if parsed.page_spans else 1,
        "char_start": 0,
        "char_end": n,
    }
    sections: list[dict[str, Any]] = [root]

    # Only headings that start inside the text and are ordered can bound a
    # section. Ties (two headings at the same offset — a TOC entry that failed its
    # offset lookup and fell back to the page start) keep the first.
    usable = [h for h in parsed.headings if 0 <= h.char_start < n and h.title.strip()]
    usable.sort(key=lambda h: (h.char_start, h.level))
    deduped = []
    seen_start = -1
    for h in usable:
        if h.char_start == seen_start:
            continue
        deduped.append(h)
        seen_start = h.char_start
    if not deduped:
        return sections

    # stack holds (level, index_into_sections) for the current ancestor chain.
    stack: list[tuple[int, int]] = [(0, 0)]
    for h in deduped:
        level = min(max(1, h.level), max_depth)
        while len(stack) > 1 and stack[-1][0] >= level:
            stack.pop()
        parent_index = stack[-1][1]
        title = " ".join(h.title.split())
        parent_path = sections[parent_index]["path"]
        index = len(sections)
        sections.append(
            {
                "parent_index": parent_index,
                "level": level,
                "ordinal": index,
                "title": title,
                # Root's title is the filename, which is already the first crumb.
                "path": f"{parent_path}{PATH_SEP}{title}",
                "page": h.page,
                "char_start": h.char_start,
                # Provisional; closed out below once the next heading is known.
                "char_end": n,
            }
        )
        stack.append((level, index))

    _close_bounds(sections, n)
    return sections


def _close_bounds(sections: list[dict[str, Any]], n: int) -> None:
    """Set each section's `char_end` to where the next same-or-shallower heading
    starts, clamped to its parent's end.

    Sections are in document order, so a single backward pass works: a section
    ends where the next section of level <= its own begins. The parent clamp is
    belt-and-braces for out-of-order headings (a PDF outline can lie).
    """
    for i, sec in enumerate(sections):
        if sec["level"] == 0:
            continue
        end = n
        for nxt in sections[i + 1 :]:
            if nxt["level"] <= sec["level"]:
                end = nxt["char_start"]
                break
        parent = sections[sec["parent_index"]] if sec["parent_index"] is not None else None
        if parent is not None and parent["level"] > 0:
            end = min(end, parent["char_end"])
        sec["char_end"] = max(sec["char_start"], end)


def section_index_for_offset(sections: list[dict[str, Any]], offset: int) -> int:
    """Index of the deepest section containing `offset` (0 = the root).

    Used to attach a chunk to a section. "Deepest" matters: a chunk inside
    "Parental Leave" must cite that, not the "Benefits" chapter that also
    contains it. Sections are ordered, so the last containing one is the deepest.
    """
    best = 0
    for i, sec in enumerate(sections):
        if sec["char_start"] <= offset < sec["char_end"]:
            if sections[best]["level"] <= sec["level"]:
                best = i
    return best
