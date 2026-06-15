"""Narrow a citation's highlight from the whole chunk to the most relevant
sentence within it.

Chunks are ~900 chars, so a citation highlight covers a whole block. After
retrieval (and reranking) we pick the chunk sentence with the most lexical
overlap with the question and tighten the citation's `char_start`/`char_end`
(and, for PDFs, the bbox rects + page) to just that sentence.

This is highlight-only: the chunk's `content` is left whole so the LLM still
sees full context, and the `[n]` marker protocol is unchanged. Lexical overlap
(not embeddings) keeps it cheap and fully local; if nothing overlaps we leave the
citation at chunk granularity (fail-safe).
"""
from __future__ import annotations

import re
from typing import Any

# Sentence boundary: end punctuation followed by whitespace. Good enough for
# highlighting; we never need linguistically perfect segmentation.
_SENTENCE_RE = re.compile(r"[^.!?]*[.!?]+|\S[^.!?]*$")
_WORD_RE = re.compile(r"[a-z0-9]+")

_STOPWORDS = frozenset(
    """a an and are as at be by for from has have how in is it its of on or that
    the this to was were what when where which who why will with you your""".split()
)


def _keywords(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS}


def _sentences(content: str) -> list[tuple[int, str]]:
    """(offset_within_content, sentence_text) for non-empty sentences."""
    out: list[tuple[int, str]] = []
    for m in _SENTENCE_RE.finditer(content):
        s = m.group()
        if s.strip():
            # Offset of the trimmed sentence within content.
            out.append((m.start() + (len(s) - len(s.lstrip())), s.strip()))
    return out


def narrow_to_sentence(question: str, chunk: dict[str, Any]) -> None:
    """Tighten `chunk`'s citation range to its most question-relevant sentence.

    Mutates `chunk` in place: `char_start`, `char_end`, `bbox`, and `page`. No-op
    (leaves chunk granularity) when there's no lexical overlap or only one
    sentence — so a citation never narrows to nothing.
    """
    content: str = chunk["content"]
    sentences = _sentences(content)
    if len(sentences) <= 1:
        return

    q_words = _keywords(question)
    if not q_words:
        return

    best_offset = -1
    best_text = ""
    best_score = 0
    for offset, sent in sentences:
        score = len(_keywords(sent) & q_words)
        if score > best_score:
            best_score = score
            best_offset = offset
            best_text = sent
    if best_score == 0:
        return  # nothing relevant — keep the whole-chunk highlight

    abs_cs = chunk["char_start"] + best_offset
    abs_ce = abs_cs + len(best_text)
    chunk["char_start"] = abs_cs
    chunk["char_end"] = abs_ce

    # Keep only the bbox rects that intersect the narrowed range; update the page
    # to wherever the sentence actually sits (a chunk can straddle a page break).
    rects = chunk.get("bbox")
    if rects:
        kept = [r for r in rects if r["ce"] > abs_cs and r["cs"] < abs_ce]
        if kept:
            chunk["bbox"] = kept
            chunk["page"] = kept[0]["page"]
