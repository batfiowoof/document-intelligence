# Roadmap — Deferred Work

Phase 1 (the working MVP) is built and verified end-to-end: upload → background
ingest → streamed answer with clickable `[n]` citations that highlight the
source passage, scoped by `org_id`, running fully locally (Ollama + local
Supabase Postgres). This file tracks what was intentionally deferred.

## Phase 2 — "real product" hardening

### 1. Separate ingestion worker (ARQ + Redis) — ✅ done (local)
Ingestion no longer runs via FastAPI `BackgroundTasks`; it runs in a standalone
**ARQ** worker backed by Redis.
- `backend/app/worker.py` defines `WorkerSettings` + an `ingest` task that reads
  the uploaded file from `storage_path` and calls the unchanged
  `app.ingestion.pipeline.ingest_document`. Run: `arq app.worker.WorkerSettings`.
- The upload endpoint (`app/api/documents.py`) enqueues a job (`arq.enqueue_job`)
  using an ARQ pool created in the app lifespan; the job carries `storage_path`,
  not the file bytes.
- Frontend status polling is unchanged.
- Config: `REDIS_URL` (added to `config.py` / `.env.example`). Local dev: a Redis
  container (`docker compose` adds `redis` + `worker` services). Prod (Upstash)
  is still pending.

### 2. Row-Level Security (multi-tenant isolation)
`org_id` columns already exist on every table. Add the enforcement layer:
- `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` + `org_id`-scoped policies on
  `collections`, `documents`, `chunks` (new migration `0002_rls.sql`).
- FastAPI verifies the Supabase JWT (`app/core/auth.py` already decodes it) and
  sets the request's `org_id` so RLS enforces isolation at the DB layer — stop
  relying on the WHERE clause alone.
- Add a tenant-isolation test: tenant A's JWT cannot read tenant B's rows even
  with a crafted query.

### 3. Supabase Storage + Auth (replace local fallbacks)
- Swap local-disk upload storage (`STORAGE_DIR`) for **Supabase Storage**;
  store the storage object path on `documents.storage_path` (column exists).
- Wire the frontend to **Supabase Auth** (login/session) and send the JWT on
  every API call; drop the `DEV_ORG_ID` fallback in prod.

### 4. Cohere reranker
Insert a rerank step between retrieval and synthesis in `app/rag/retrieval.py`:
fetch a wider top-k from pgvector, rerank with **Cohere Rerank**, keep the best
N before building the prompt. Config: `COHERE_API_KEY`, gated by a flag.

### 5. PDF coordinate highlighting
Phase 1 highlights character ranges in extracted text. For PDFs, also capture
`page` + bounding-box at parse time (pymupdf `page.get_text("dict")` gives spans
with bboxes) and highlight over the **rendered PDF** in the viewer instead of the
plain-text view. Store bbox alongside `char_start/char_end` on `chunks`.

### 6. Deploy
Vercel (frontend) · Railway/Fly.io (FastAPI + ARQ worker as containers) ·
Supabase (DB/storage/auth) · Upstash (Redis).

## Smaller follow-ups

- **Citation granularity.** Chunks are 900 chars, so a highlight covers ~that
  span. Tighten by reducing chunk size or recording sentence-level offsets
  within a chunk so a citation highlights the specific sentence, not the block.
- **Ingestion progress.** Surface per-stage status (parsing / embedding / done)
  and a progress percentage, not just `pending → processing → ready`.
- **Collections UI.** Backend supports collections; the frontend doesn't expose
  creating/selecting them or scoping a query to one yet.
- **Larger local LLM.** Default is `qwen2.5:3b` because the dev GPU is 8 GB
  (~4.3 GB usable for weights). On bigger hardware set `LLM_MODEL=qwen2.5:7b`
  or `qwen2.5:14b` — single env var, no code change.
- **Error retries.** Failed ingestions are terminal; add a retry/requeue path.
