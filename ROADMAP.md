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

### 4. Cohere reranker — ✅ done (local, opt-in)
A rerank step sits between retrieval and synthesis, **off by default** so the
stack stays fully local:
- `app/rag/rerank.py` calls **Cohere Rerank v2** over `httpx` (no vendor SDK,
  matching the convention). `app/rag/retrieval.py` fetches `RERANK_CANDIDATES`
  (default 24) from pgvector when enabled, reranks, and keeps the top `TOP_K`.
- Config: `RERANK_ENABLED`, `COHERE_API_KEY`, `COHERE_RERANK_MODEL`
  (`rerank-v4.0-pro`; configurable since access varies by account tier),
  `RERANK_CANDIDATES`.
- **Graceful degradation** is load-bearing: any Cohere error (empty/bad key,
  timeout, non-2xx) logs a warning and falls back to vector order — it never
  fails a query. The `[n]` marker protocol is unchanged; rerank only reorders
  which chunks enter context.

### 5. PDF coordinate highlighting — ✅ done (local)
Phase 1 highlighted character ranges in extracted text. PDFs now also highlight
the exact region over the **rendered PDF**:
- `app/ingestion/parser.py` builds `extracted_text` **and** per-span bboxes in a
  single pass over `page.get_text("dict")` — they must share one iteration or the
  char offsets won't line up with the boxes. `app/ingestion/chunker.py` maps each
  chunk's char range onto those spans, merging per line into highlight rects.
- New nullable columns (`supabase/migrations/0004_pdf_bbox.sql`): `chunks.bbox`
  (jsonb rects) and `documents.page_dims` (per-page point dimensions). Additive —
  **no re-embedding**; docx/txt and PDFs ingested before this keep the text path.
- `GET /documents/{id}/file` streams the original bytes (RLS-scoped). The
  frontend uses **react-pdf** in `app/components/PdfView.tsx` (loaded client-only
  via `next/dynamic`), fetching the file as an auth'd blob URL and overlaying
  highlight rects (PyMuPDF top-left points → `point * scale`). `DocumentViewer`
  branches: PDF+bbox → rendered overlay, else → the existing text highlight.
- Known limitation: the point→pixel transform assumes no page `/Rotate` and a
  cropbox at the origin (the common case). Rotated/offset-cropbox PDFs would need
  the rotation + cropbox offset folded into the transform.

### 6. Deploy
Vercel (frontend) · Railway/Fly.io (FastAPI + ARQ worker as containers) ·
Supabase (DB/storage/auth) · Upstash (Redis).

## Smaller follow-ups

- **Citation granularity — ✅ done.** A query-time step (`app/rag/highlight.py`)
  narrows each citation to the chunk sentence with the most lexical overlap with
  the question, tightening `char_start/char_end` and (for PDFs) the bbox rects +
  page. Highlight-only: the chunk `content` fed to the LLM is unchanged, and the
  `[n]` marker protocol is untouched. Falls back to chunk granularity on no
  overlap. The chunker now stores the **stripped** char range so `content`
  maps 1:1 to `extracted_text[char_start:char_end]`, and each bbox rect carries
  the `cs/ce` it covers so rects can be filtered to the sentence.
- **Ingestion progress — ✅ done.** `documents.progress` (0–100,
  `0005_ingestion_progress.sql`) is updated by the worker across parse → embed
  (per-batch) → store → ready; the sidebar shows a progress bar + `Processing… N%`.
- **Collections UI — ✅ done.** The sidebar has a collection selector + inline
  create; the active collection scopes uploads (`collection_id`), the query
  (`/query` `collection_id`), and client-side-filters the document list. Backend
  was already in place (`api/collections.py`).
- **Larger local LLM — ✅ already supported.** `LLM_MODEL` is a config var; set
  `qwen2.5:7b`/`14b` on bigger hardware — single env var, no code change. Default
  stays `qwen2.5:3b` for the 8 GB dev GPU.
- **Error retries — ✅ done.** `POST /documents/{id}/retry` requeues a *failed*
  document (reuses the stored bytes via `storage_path`), resetting it to
  `pending`; the sidebar shows a **Retry** button on failed docs.

## Post-launch findings — citation accuracy session

Captured while debugging a real citation bug: the local model mislabeled which
`[n]` supported a claim, so a citation highlighted the orphan fragment
*"to backend services"* instead of the bullet it quoted. Root cause was the
`CHUNK_OVERLAP=150` duplicating a passage across two chunks, with the model
pointing at the overlap-tail copy.

### Shipped (committed) — citation resolution (`frontend/app/components/Chat.tsx`)
- **Re-routing.** Each `[n]` chip now resolves to the retrieved chunk whose
  passage best overlaps the claim sentence (margin-guarded so a near-tie keeps
  the model's labeled chunk), not blindly the model's marker. Display numbers
  re-keyed by resolved `chunk_id`.
- **Adjacent-duplicate collapse.** A claim the model hedges with `[2][3]` that
  re-route to the same source renders as a single chip.
- Render-time only; the inline-`[n]` marker protocol is unchanged.

### Open correctness bugs
- **Chunker starts chunks mid-word** (`backend/app/ingestion/chunker.py:115`).
  The chunk *end* snaps to whitespace (`rfind(" ")`, line 88) but the next
  *start* (`end - CHUNK_OVERLAP`) does not — chunks begin `"ucation…"`,
  `"buted…"`. Hurts embeddings and creates the orphan-fragment overlap tail.
  Fix: advance `start` to the next whitespace boundary, clamped under `end`, and
  keep `content == text[char_start:char_end]` exact. **Requires a re-ingest /
  re-embed of every document** — not a silent migration.
- **Relevance gate crashes on legacy citations without `content`.** The
  `toLowerCase` console error on load is `keywords(citation.content)` hitting
  `undefined` for conversations persisted before the `content` field existed.
  Fix: null-safe `keywords()` + treat missing `content` as zero-overlap (fall
  back to the labeled chunk). Cheap, no re-ingest.

### Quality follow-ups (build on already-done work)
- **Citation-accuracy eval harness.** No harness exists. Fix a set of
  (question → expected source line) pairs and assert the resolved citation's
  char range intersects the expected line, so retrieval/prompt/model changes are
  measured, not guessed.
- **Enable reranking by default / go local.** The Cohere reranker (step 4) is
  done but opt-in and cloud. Reranking would have surfaced the full-bullet chunk
  above the orphan tail here — consider a local cross-encoder to keep the fully
  local promise while improving ordering.
- **Boundary-aware chunking.** Beyond the mid-word fix, prefer splitting on
  blank-line / bullet (`•`) / heading boundaries so a bullet or paragraph is
  never cut across two chunks — removes most of the duplicate-passage problem
  that forces re-routing.
- **Multi-line highlight merge.** The query-time narrowing (done) picks one
  newline-delimited line; PDF line-wrapping means a bullet highlights only its
  first visual line. Merge consecutive lines of the same bullet/sentence so the
  highlight covers the whole claim.

### Testing gap
Coverage today is **only** `backend/tests/test_rls_isolation.py`; **no frontend
tests at all** and nothing for ingestion/chunking/retrieval/highlighting.
Highest-value additions: chunker offset/word-boundary invariants,
`narrow_to_sentence` (orphan-fragment case), and `AnswerText` resolution
(re-routing margin, display numbering, duplicate-collapse, null-`content`).
