"""Character-offset-preserving chunker.

Chunks carry char_start/char_end into the document's extracted text and the
page they begin on. These offsets are the source of truth used by the frontend
to scroll to and highlight the cited passage.
"""
from __future__ import annotations

from typing import Any

from app.ingestion.parser import ParsedDocument

CHUNK_SIZE = 900          # characters
CHUNK_OVERLAP = 150       # characters


def chunk_document(parsed: ParsedDocument) -> list[dict[str, Any]]:
    text = parsed.text
    n = len(text)
    chunks: list[dict[str, Any]] = []
    ordinal = 0
    start = 0
    step = max(1, CHUNK_SIZE - CHUNK_OVERLAP)

    while start < n:
        end = min(start + CHUNK_SIZE, n)
        # Prefer to end on a whitespace boundary for cleaner chunks.
        if end < n:
            ws = text.rfind(" ", start + step, end)
            if ws != -1:
                end = ws

        content = text[start:end].strip()
        if content:
            chunks.append(
                {
                    "ordinal": ordinal,
                    "page": parsed.page_for_offset(start),
                    "char_start": start,
                    "char_end": end,
                    "content": content,
                }
            )
            ordinal += 1

        if end >= n:
            break
        start = max(end - CHUNK_OVERLAP, start + 1)

    return chunks
