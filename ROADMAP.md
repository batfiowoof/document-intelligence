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

### 2. Row-Level Security (multi-tenant isolation) — ✅ done (local)
`org_id` columns already existed on every table; the enforcement layer is now in
place (`supabase/migrations/0002_rls.sql`):
- A dedicated **non-superuser** role `app_user` connects the API + worker
  (`DATABASE_URL`). This is load-bearing: RLS is bypassed for superusers/table
  owners, so the Phase 1 `postgres` connection would have silently disabled it.
- `ENABLE ROW LEVEL SECURITY` + a `FOR ALL` `org_isolation` policy on
  `collections`, `documents`, `chunks`, keyed on a transaction-local GUC
  `app.org_id`. Unset GUC ⇒ NULL ⇒ no rows (fail-closed).
- `app/db/database.py:org_connection(org_id)` opens a transaction, sets the GUC
  with `set_config(..., is_local => true)` (so it can't leak across pooled
  connections), and yields the connection. Every `queries.py` function and the
  ingestion worker route through it; `org_id` resolved by `app/core/auth.py`
  (JWT claim or `DEV_ORG_ID` fallback) is what gets fed in.
- Tenant-isolation tests in `backend/tests/test_rls_isolation.py` (connect as
  `app_user`, not `postgres`): cross-org reads/select-by-id return nothing, an
  unset GUC is fail-closed, and a cross-org INSERT is rejected by WITH CHECK.

Done in step 3: the JWT can be made **mandatory** via `AUTH_REQUIRED=true`, which
drops the `DEV_ORG_ID` fallback so an unauthenticated request 401s instead of
resolving to the dev org.

### 3. Supabase Storage + Auth (replace local fallbacks) — ✅ done (local)
- Uploads go to **Supabase Storage** instead of local disk: a pluggable storage
  client (`backend/app/core/storage.py`, `STORAGE_BACKEND=local|supabase`) writes
  the object under `<org_id>/<uuid>_<file>` and the worker downloads it back, so
  the API and worker no longer need a shared disk volume. `documents.storage_path`
  now holds the object key.
- **Supabase Auth** is wired into the frontend (`AuthProvider` + login gate;
  `@supabase/supabase-js`), and every backend call carries the access token
  (`authHeaders()` in `frontend/app/lib/api.ts`). A signup trigger
  (`supabase/migrations/0003_auth.sql`) creates a personal org + `org_members`
  row and writes `org_id` into the user's `app_metadata`, which GoTrue surfaces
  as a JWT claim — so `app/core/auth.py` resolves the org from the token. With
  `AUTH_REQUIRED=true` the JWT is mandatory (no `DEV_ORG_ID` fallback).

Still pending for prod: hosting (step 6) and migrating the Supabase-CLI-free
docker-compose DB to the full Supabase stack (it still runs plain pgvector with
`STORAGE_BACKEND=local` + `AUTH_REQUIRED=false`).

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
