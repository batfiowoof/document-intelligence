"""Generate a short document summary + starter questions from extracted text.

A worker post-ingest step (app/ingestion/pipeline.py) calls this once per
document so the viewer can show a 2-3 sentence summary and 3 clickable starter
questions. Best-effort, mirroring condense.py: a single non-streaming LLM call,
and any failure / unparseable output returns (None, []) so ingestion never fails
over a summary. The [n] citation protocol is untouched — this output is metadata.
"""
from __future__ import annotations

import logging

from app.core.ollama import ollama

logger = logging.getLogger(__name__)

SUMMARY_SYSTEM = (
    "You summarize a document for a reader who hasn't opened it. From the text "
    "provided, write a faithful 2-3 sentence summary and 3 starter questions the "
    "document can answer. Do not invent facts. Respond in EXACTLY this format, "
    "with no preamble:\n"
    "SUMMARY: <2-3 sentences>\n"
    "QUESTIONS:\n"
    "- <question 1>\n"
    "- <question 2>\n"
    "- <question 3>"
)

# Bound the context fed to the model (the opening of a document is the most
# summary-relevant part, and this keeps the call cheap on a small GPU).
_MAX_INPUT_CHARS = 6000
_NUM_PREDICT = 256


def _parse(out: str) -> tuple[str | None, list[str]]:
    """Pull the summary + questions out of the SUMMARY:/QUESTIONS: format. Returns
    (None, []) on a parse miss so the caller can skip storing anything."""
    text = (out or "").strip()
    if "SUMMARY:" not in text:
        return None, []
    after = text.split("SUMMARY:", 1)[1]
    summary_part, _, questions_part = after.partition("QUESTIONS:")
    summary = summary_part.strip()
    questions: list[str] = []
    for line in questions_part.splitlines():
        line = line.strip()
        if line.startswith("-"):
            q = line.lstrip("-").strip()
            if q:
                questions.append(q)
    return (summary or None), questions[:3]


async def generate_summary(text: str) -> tuple[str | None, list[str]]:
    """Return (summary, suggested_questions). Empty/whitespace input or any error
    yields (None, []) — the caller stores nothing and ingestion continues."""
    snippet = (text or "").strip()[:_MAX_INPUT_CHARS]
    if not snippet:
        return None, []
    try:
        out = await ollama.chat(
            [
                {"role": "system", "content": SUMMARY_SYSTEM},
                {"role": "user", "content": f"Document:\n{snippet}"},
            ],
            temperature=0.2,
            num_predict=_NUM_PREDICT,
        )
    except Exception:
        logger.warning("Summary generation failed", exc_info=True)
        return None, []
    return _parse(out)
