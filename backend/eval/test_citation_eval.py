"""Citation-accuracy eval harness (opt-in, stack-gated).

Measures — rather than guesses — whether retrieval + highlight narrowing point a
citation at the *right* source line. For a fixed set of (question -> expected
source line) pairs it ingests a small fixture document, runs the real
`retrieve()` path, and checks that some returned chunk's narrowed
`[char_start, char_end)` intersects the expected line's char range.

This is an INTEGRATION eval: it needs the database up (migrations applied) **and**
Ollama reachable (bge-m3 for embeddings). It is deliberately kept out of the unit
suite — `pytest.ini` sets `testpaths = tests`, so a bare `pytest` won't collect it.

Run it explicitly with the stack up (DB + Ollama):

    .venv\\Scripts\\python.exe -m pytest -q eval

It skips (does not fail) when the DB or Ollama is unreachable, so it's safe to run
anywhere. Re-run after any retrieval / prompt / chunker / model change to see the
pass-rate move.
"""
from __future__ import annotations

import os
import uuid

import asyncpg
import httpx
import pytest

from app.core.ollama import ollama
from app.db import queries
from app.ingestion.pipeline import ingest_document
from app.rag.retrieval import retrieve

ADMIN_DSN = os.getenv(
    "ADMIN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)

# A small, unambiguous fixture: each line is a distinct fact so a question maps to
# exactly one source line. extracted_text == this string (txt path, no transform),
# so we can locate each expected line by substring.
FIXTURE = """Acme Corp Employee Handbook

Reimbursement: Submit expense receipts within thirty days of the purchase date.
Vacation: Full-time employees accrue fifteen days of paid leave each calendar year.
Security: Two-factor authentication is required to access all internal systems.
Equipment: A laptop and an external monitor are issued to every new hire on day one.
Remote work: Staff may work from home up to three days per week with manager approval.
"""

# (question, expected source line substring) — the highlight should land on the line.
PAIRS: list[tuple[str, str]] = [
    ("How many days do I have to submit expense receipts?",
     "Submit expense receipts within thirty days of the purchase date."),
    ("How much paid leave do full-time employees get?",
     "Full-time employees accrue fifteen days of paid leave each calendar year."),
    ("What authentication is required for internal systems?",
     "Two-factor authentication is required to access all internal systems."),
    ("What equipment does a new hire receive?",
     "A laptop and an external monitor are issued to every new hire on day one."),
    ("How many days a week can staff work remotely?",
     "Staff may work from home up to three days per week with manager approval."),
]


def _intersects(a0: int, a1: int, b0: int, b1: int) -> bool:
    """Do half-open ranges [a0, a1) and [b0, b1) overlap?"""
    return a0 < b1 and b0 < a1


async def _connect(dsn: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(dsn, timeout=5)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"database not reachable ({dsn.split('@')[-1]}): {exc}")


async def _require_ollama() -> None:
    try:
        await ollama.embed_one("healthcheck", keep_alive=0)
    except (httpx.HTTPError, OSError) as exc:
        pytest.skip(f"Ollama not reachable: {exc}")


async def test_citation_accuracy() -> None:
    await _require_ollama()

    org_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    admin = await _connect(ADMIN_DSN)
    try:
        await admin.execute(
            "INSERT INTO orgs (id, name) VALUES ($1, 'Eval Org') ON CONFLICT DO NOTHING",
            org_id,
        )
        await admin.execute(
            "INSERT INTO documents (id, org_id, filename, storage_path, status) "
            "VALUES ($1, $2, 'handbook.txt', 'eval/handbook.txt', 'pending')",
            doc_id,
            org_id,
        )

        # Ingest through the real pipeline (parse -> chunk -> embed -> store).
        await ingest_document(
            str(org_id), str(doc_id), FIXTURE.encode("utf-8"), "text/plain", "handbook.txt"
        )

        results: list[tuple[str, bool]] = []
        for question, expected in PAIRS:
            line_start = FIXTURE.index(expected)
            line_end = line_start + len(expected)
            chunks = await retrieve(str(org_id), question, document_ids=[str(doc_id)])
            hit = any(
                _intersects(c["char_start"], c["char_end"], line_start, line_end)
                for c in chunks
            )
            results.append((question, hit))

        passed = sum(1 for _, ok in results if ok)
        total = len(results)
        print(f"\nCitation accuracy: {passed}/{total} ({100 * passed // total}%)")
        for q, ok in results:
            print(f"  [{'PASS' if ok else 'FAIL'}] {q}")

        # The fixture is unambiguous; every pair should resolve to its line. Tighten
        # or loosen this threshold as the harness grows to harder, noisier pairs.
        assert passed == total, f"{total - passed} citation(s) missed their source line"
    finally:
        await queries.delete_chunks(str(org_id), str(doc_id))
        await admin.execute("DELETE FROM documents WHERE id = $1", doc_id)
        await admin.execute("DELETE FROM orgs WHERE id = $1", org_id)
        await admin.close()
