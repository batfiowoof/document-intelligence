# Document Intelligence

AI document reader: upload documents, ask questions, get streamed answers with
**clickable citations** that scroll to and highlight the exact source passage.
RAG over a pgvector store, multi-tenant, async end-to-end. Runs fully locally
(Ollama for both embeddings and the LLM; Supabase via Docker for Postgres).

## Architecture

```
frontend/  Next.js (App Router) + Tailwind — upload UI, SSE chat, doc viewer w/ highlight
backend/   FastAPI (async) — ingestion pipeline, retrieval, SSE query endpoint
supabase/  Postgres + pgvector migrations (Auth/Storage in Phase 2)
worker/    ARQ worker (Phase 2 — ingestion currently runs via BackgroundTasks)
```

Data flow:
`upload → store + documents row (pending) → BackgroundTasks ingest → parse →
chunk (char offsets + page) → embed (bge-m3) → chunks rows → status=ready`
`query → embed question → pgvector top-k (org-scoped) → numbered context →
qwen2.5 streams prose with [n] markers → SSE → frontend resolves [n] to stored
chunk metadata → highlight`

## Citation mechanism (load-bearing — do not "improve" into structured output)

The LLM **only emits inline `[n]` markers** referencing numbered context chunks.
It never produces character offsets, quotes, page numbers, or filenames — those
are computed at **ingestion time** and stored on each `chunks` row
(`page`, `char_start`, `char_end` into `documents.extracted_text`). The frontend
resolves each `[n]` against that stored metadata to highlight.

Why: a local 7–14B model hallucinates offsets, and JSON-schema structured output
can't be parsed until complete — which breaks token streaming. Inline markers
stream as plain text and degrade gracefully. This is a deliberate deviation from
the original "structured output for citations" spec.

## Conventions

- **Backend is async end-to-end.** Use `async def`, `httpx` for external calls
  (Ollama), `asyncpg` for the DB. No sync DB drivers.
- **Every query is scoped by `org_id`.** All data-access functions in
  `backend/app/db/queries.py` take `org_id`. Phase 2 adds Postgres RLS keyed on
  the same `org_id`; never rely on the WHERE clause alone once RLS lands.
- **Embedding dimension (1024 for bge-m3) is a migration constant.** Changing the
  embed model means changing `vector(1024)` in the migration and re-embedding
  everything. The `chunks.embedding` index is HNSW + cosine.
- Pydantic schemas live in `backend/app/schemas/`. SSE events: `citations`
  (first), then `token` deltas, then `done`.

## Running locally

Prerequisites: Docker Desktop running, Ollama running (`ollama serve`) with
`bge-m3` and `qwen2.5:14b` pulled, Node 20+, Python 3.11+.

```powershell
# 1. Database (Postgres + pgvector via local Supabase)
npx supabase start          # first run pulls Docker images
npx supabase db reset       # applies supabase/migrations/*.sql (seeds Dev Org)

# 2. Backend API  (http://localhost:8000, docs at /docs)
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --app-dir backend

# 3. Frontend  (http://localhost:3000)
cd frontend; npm run dev
```

Config: copy `backend/.env.example` to `backend/.env`. The default
`DATABASE_URL` matches local Supabase (port 54322). `DEV_ORG_ID` matches the
seeded org so Phase 1 runs without auth.

## Phase 1 (current) vs Phase 2

- **Phase 1 (built):** local-disk file storage, ingestion via FastAPI
  `BackgroundTasks`, dev-org fallback auth, char-range highlighting over
  extracted text. No RLS, no reranker.
- **Phase 2 (planned):** ARQ + Redis (Upstash) worker, Supabase Storage + Auth,
  Postgres RLS policies + JWT→org wiring, Cohere reranker, PDF coordinate
  (bbox) highlighting over the rendered PDF.

## Key files

- `backend/app/core/ollama.py` — Ollama embed + streaming chat client
- `backend/app/ingestion/{parser,chunker,pipeline}.py` — parse→chunk→embed
- `backend/app/rag/{retrieval,prompt}.py` — top-k search + cited-answer prompt
- `backend/app/api/query.py` — SSE streaming endpoint
- `backend/app/db/queries.py` — org-scoped data access (incl. vector search)
- `supabase/migrations/0001_init.sql` — schema, HNSW index, dev seed
