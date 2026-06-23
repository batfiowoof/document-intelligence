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
- **Chunker started chunks mid-word — ✅ fixed** (`backend/app/ingestion/chunker.py`).
  The chunk *end* snapped to whitespace but the next *start* (`end - CHUNK_OVERLAP`)
  did not — chunks began `"ucation…"`. `_next_start` now snaps the overlap start
  *forward* to the next line/word boundary (backward fallback for long unbroken
  runs), clamped for forward progress, keeping `content == text[char_start:char_end]`
  exact. Re-embed mechanism (below) ships with it. See "Boundary-aware chunking".
- **Relevance gate crashed on legacy citations without `content` — ✅ fixed.** The
  `toLowerCase` console error was `keywords(citation.content)` hitting `undefined`
  for conversations persisted before the `content` field existed. `keywords()` is
  now null-safe (extracted to `frontend/app/lib/citations.ts`); a content-less
  citation scores zero overlap (so `resolveCitation` keeps the labeled chunk) and
  the relevance gate is **bypassed** when `content` is missing, so legacy chips
  still render and highlight. `Citation.content` is now optional in `api.ts`.

### Quality follow-ups (build on already-done work)
- **Citation-accuracy eval harness — ✅ done** (`backend/eval/test_citation_eval.py`,
  opt-in/stack-gated). Fixed (question → expected source line) pairs ingest a small
  fixture doc, run the real `retrieve()` path, and assert the narrowed citation's
  char range intersects the expected line; prints a pass-rate. Kept out of the unit
  suite (`pytest.ini testpaths = tests`); run with `pytest eval` (DB + Ollama up),
  skips when the stack is down.
- **Boundary-aware chunking — ✅ done.** `_best_break` now ends a chunk on the
  latest natural boundary in its window — paragraph (blank line) > line / bullet /
  heading > sentence end > whitespace — so a bullet or paragraph is no longer cut
  across two chunks, removing most of the duplicate-passage problem that forced
  re-routing. Subsumes the mid-word fix above.
- **Enable reranking by default / go local — ✅ local backend shipped** (Section A).
  `RERANK_BACKEND=local` runs a fully-local multilingual cross-encoder, so reranking
  no longer requires a cloud key. Still off by default (deps are opt-in / CPU latency),
  but it's now a one-knob-on path that keeps the fully-local promise.
- **Multi-line highlight merge — ✅ done.** The query-time narrowing used to split a
  PDF sentence on every physical-line `\n`, so a wrapped sentence/bullet highlighted
  only its first visual line. Fixed in `app/rag/highlight.py` (the right layer — the
  rect clip already handled multi-line ranges): `_soften_wraps` rejoins intra-sentence
  wrap-`\n` into spaces (1:1 length, offsets unchanged) before sentence segmentation,
  while `\n\n` block boundaries and list-item markers (`_LIST_ITEM_RE`) stay hard so
  bullets/paragraphs still segment. PDF-only (gated on `bbox` present); text-path
  chunks (docx/md/csv) are untouched. Tests in `tests/test_highlight.py`.

### Re-embedding after a chunker/parser change
The chunker fix changes chunk boundaries, so existing documents must be re-ingested.
`backend/app/ingestion/pipeline.py` now calls `queries.delete_chunks` before
`insert_chunks`, so a re-ingest *replaces* a document's chunks instead of appending
duplicates (there is no unique constraint on `chunks(document_id, ordinal)`). To
re-embed everything, with the stack up (DB + Redis + worker + Ollama) run from
`backend/`:

```powershell
.venv\Scripts\python.exe -m scripts.reingest_all          # all 'ready' docs
.venv\Scripts\python.exe -m scripts.reingest_all --all     # every doc, any status
```

The script lists documents via the admin DSN and enqueues one `ingest` job per doc
(same args as the retry path). The parser is unchanged, so `extracted_text` and its
char offsets are stable — previously-persisted citations and open conversations keep
working; only new queries get the new chunk boundaries.

### Testing gap — ✅ largely closed
Was **only** `backend/tests/test_rls_isolation.py`. Added: `backend/tests/test_chunker.py`
(offset + word-boundary + boundary-preference + coverage/overlap/termination
invariants), the frontend test stack (vitest, node env — `npm run test`) with
`frontend/app/lib/citations.test.ts` (re-routing margin, display numbering,
duplicate-collapse, relevance gate, null-`content`), and the citation-accuracy eval
above. `narrow_to_sentence` was already covered by `backend/tests/test_highlight.py`.
Still uncovered: retrieval fusion/rerank and PDF bbox mapping.

## Next wave — feature roadmap

A second round of features, sequenced low-risk-first. Two hard constraints recur,
so they're stated once here:
- **8 GB dev GPU cycles models sequentially.** `retrieval.py` already unloads the
  embedder (`keep_alive=0`) so the LLM fits. Anything adding a *third* model (a
  local reranker) inherits load/unload latency or a "bigger hardware" caveat.
- **Some items pull system/ops dependencies** (Tesseract for OCR; deploy spans
  four hosted services) — sequenced last.

### 0. Server-side saved conversations — ✅ done (local)
Chat threads were client-only (`useConversations.ts` localStorage); a refresh on
another device lost them. Now persisted per org, mirroring the RLS pattern:
- `supabase/migrations/0007_conversations.sql`: `conversations` (with a tri-state
  `document_ids uuid[]` scope: NULL = all docs, `{}` = must-pick, `{ids}` = scoped)
  + `conversation_messages` (raw `citations jsonb`), both org-isolated.
- `app/db/queries.py` (list/get/upsert/append/rename/delete) + `app/api/conversations.py`
  (GET list/one, PATCH rename, DELETE). Creation + message persistence happen in
  `app/api/query.py` **during the stream**: it lazily upserts the conversation
  (client-chosen id) and appends both turns, persisting the **raw** SSE citations so
  the client re-renders identically on reload (`planCitations` at render time — the
  `[n]` protocol is untouched). All persistence is best-effort (a DB error never
  breaks SSE). `append_user_message` dedupes the Retry re-POST (else N retries →
  N+1 question copies).
- Frontend: `useConversations.ts` re-pointed at the API (summaries on mount,
  messages lazy-loaded on select) behind its existing interface, so
  `page.tsx`/`Chat`/`Sidebar` barely changed; Sidebar gained inline **rename**.
- Tests: `backend/tests/test_conversations_rls.py` (org isolation, incl. messages).
- Org-scoped (not user-scoped) is deliberate: the signup trigger makes a personal
  org per user, so today org-scoped == user-private. Multi-member shared workspaces
  would need a `user_id` column + policy refinement.

### A. Retrieval & answer quality
- **Local cross-encoder reranker — ✅ done (local, opt-in by install).** A `local`
  backend in `app/rag/rerank.py` selected by `RERANK_BACKEND=cohere|local` runs
  `BAAI/bge-reranker-v2-m3` (multilingual — matches retrieval's Cyrillic support) via
  sentence-transformers, keeping the graceful-fallback contract (missing dep / load /
  inference error → vector order). **VRAM strategy: CPU by default** (`RERANK_DEVICE`),
  so it never contends with the embedder/LLM on the 8 GB GPU — a few seconds/query,
  but no load/unload dance. Deps are **not** in the base install (torch is ~2GB):
  `pip install -r requirements-rerank.txt` then `RERANK_ENABLED=true RERANK_BACKEND=local`.
  The cross-encoder runs in a worker thread (`asyncio.to_thread`) so it doesn't block
  the event loop; the model is cached process-wide. Off by default; the cohere backend
  is unchanged. Tests: `tests/test_rerank.py` (reorder + missing-dep fallback, no torch
  needed). Would have surfaced the full-bullet chunk over the orphan tail in the
  citation-bug session.
- **Multi-line highlight merge — ✅ done** *(also tracked under "Smaller follow-ups")*.
  Fixed in `app/rag/highlight.py` (not the chunker/overlay — that was the wrong layer):
  wrap-`\n` are rejoined before segmentation so a wrapped sentence/bullet highlights in
  full, with `\n\n` and list markers kept as hard boundaries. PDF-only.
- **Table-aware chunking — ✅ done (local).** `app/ingestion/parser.py` detects PDF
  tables (PyMuPDF `page.find_tables()`, guarded — degenerate detections dropped, any
  error falls back to the plain text path), serializes each to a markdown table
  (reusing `_rows_to_markdown`), and emits it **once** in reading position as a single
  synthetic span carrying the whole-table bbox; the cell spans inside the table rect
  are skipped so the text isn't double-emitted. `ParsedDocument.atomic_ranges` (a new,
  default-empty parser→chunker contract) lists char ranges the chunker must keep whole:
  `chunk_document` snaps a chunk boundary out of any such range (a table is its own
  chunk, even past `CHUNK_SIZE`) and advances without overlap so it's neither split nor
  duplicated. Empty `atomic_ranges` ⇒ chunking is byte-for-byte unchanged (docx/txt/
  pptx/csv/xlsx and table-free PDFs). Highlight is **whole-table**: the synthetic span
  carries an `is_table` flag (surfaced on its bbox rect) and the query-time narrowing
  (`app/rag/highlight.py`) skips table chunks — markdown rows don't map linearly onto
  the single table rect, so narrowing would carve a meaningless sub-strip. PDF-only;
  CSV/XLSX already serialize to
  markdown upstream. Re-ingest to pick up new boundaries (`scripts.reingest_all`); no
  migration. Tests: `tests/test_parser.py` (table → atomic markdown span, no double-
  emit, end-to-end one-chunk) + `tests/test_chunker.py` (atomic kept whole, empty = no-op).

### B. Knowledge sources
- **More file types — ✅ done (local).** `parser.py:parse_document` now also
  handles `.pptx` (python-pptx), `.html`/`.htm` (BeautifulSoup), `.md`/`.markdown`
  (raw UTF-8, syntax preserved so offsets map 1:1), `.csv` (stdlib `csv`) and
  `.xlsx` (openpyxl) — the last two serialized to **markdown tables**. Each returns
  a `ParsedDocument` with contiguous `page_spans` (pptx slide / xlsx sheet = a
  page) and **empty** `spans`/`page_dims`, so all ride the existing text-highlight
  path — **no schema change, no DocumentViewer change**. Dispatch is
  **extension-first** (browser MIME is unreliable, and the `_parse_txt` fallback
  would silently turn a binary `.pptx`/`.xlsx` into garbage): every binary type
  matches before the txt fallback. Sidebar `ACCEPT`/`ALLOWED_EXT` + the i18n
  copy (en/bg) updated. New deps pinned in `requirements.txt`. Tests:
  `backend/tests/test_parser.py` (round-trip, `page_spans` tiling, binary
  dispatch, empty-input guards). A doc that parses to no extractable text
  (image-only pptx, script-only HTML, empty CSV) is marked `failed` with
  "No extractable text found" by the existing pipeline 0-chunk guard — not stuck.
  Accepted limitations: pptx extracts **text frames only** (tables/charts in
  graphicFrame shapes are skipped); xlsx uses `data_only=True`, so a formula cell
  with no Excel-cached value reads as blank.
- **OCR for scanned PDFs** *(⚠ system dep: Tesseract)*. When a PDF page yields
  near-empty text, fall back to `page.get_textpage_ocr()`. Gate behind `OCR_ENABLED`;
  add Tesseract to the worker Dockerfile.

### C. Collaboration & product *(builds on saved conversations)*
- **Answer feedback (👍/👎) — ✅ done (local).** `message_feedback`
  (`0008_message_feedback.sql`), org-isolated like the conversations tables, keys a
  vote by `(conversation_id, message_ordinal)` — `append_message` now `RETURNING
  ordinal` and the query SSE `done` event carries that ordinal so the client can
  attach feedback to a freshly-streamed answer; `get_conversation` left-joins the
  vote so a reloaded thread shows the thumb state. `POST
  /conversations/{id}/feedback` (rating up/down/null=clear) + `setMessageFeedback`
  in `api.ts`; optimistic 👍/👎 `IconButton`s under each persisted assistant answer
  in `Chat.tsx`. RLS tests in `backend/tests/test_feedback_rls.py`. Rating-only for
  now; wiring it into the citation-accuracy eval (`backend/eval/`) is the follow-up.
- **Doc summaries + suggested questions — ✅ done (local).** A best-effort
  post-ingest worker step (`app/rag/summary.py`, gated by `SUMMARY_ENABLED`) asks
  the LLM once for a 2–3 sentence summary + 3 starter questions, stored on
  `documents` (`0009_doc_summaries.sql`, additive/nullable — **no re-embedding**).
  The pipeline frees the embedder (`keep_alive=0` on the final embed batch) before
  the summary LLM call so it fits the 8 GB GPU; any failure leaves the doc
  summary-less and never blocks `ready`. `DocumentViewer` shows a collapsible
  summary panel + question chips that drop into the chat input (Source → Chat wire
  via `onAskQuestion`/`pendingQuestion`). New docs only — existing docs gain a
  summary on re-ingest (`scripts.reingest_all`).
- **Export / share an answer — ✅ done (local).** A per-answer export menu in
  `Chat.tsx` (next to the 👍/👎 controls) does **Copy as Markdown**, **Download .md**,
  **Print / Save as PDF**, and **Share…** (Web Share when available). `app/lib/exportAnswer.ts`
  builds the Markdown by reusing `planCitations`, so the exported `[n]`/Sources numbering
  matches the on-screen chips (the raw `marker` is a retrieval rank, not the display
  number); PDF is a zero-dep print path (`PrintAnswer.tsx` + a `@media print` block in
  `globals.css`). "Share" = file/clipboard, not a hosted public link. Tests:
  `app/lib/exportAnswer.test.ts`.
- **Team management — ✅ done (local).** Multi-member orgs with token-based invite
  links, roles, and private/shared collections. The signup trigger still gives each
  user a personal org, so a user can now belong to several; the client selects the
  active org via an `X-Org-Id` header and the backend **verifies membership before
  setting the RLS GUC** — `app/core/auth.py` resolves a `Principal(user_id, org_id,
  role)` (the JWT `app_metadata.org_id` demotes to a default), with `require_role` for
  owner-only routes. `org_connection` now also sets `app.user_id` (from a request
  ContextVar) so the refined collections policy (`0012`) gates private collections to
  their owner; documents/chunks inherit visibility via a `_DOC_VISIBLE` EXISTS in
  `queries.py`. SECURITY DEFINER fns (`0010`/`0011`) handle the pre-context / cross-org
  operations (`user_role`, `list_user_orgs`, `accept_invite`). APIs: `members`,
  `invites`, `orgs`. Frontend: Zustand `orgStore` + `X-Org-Id` header, an org switcher
  and **Team** modal in the sidebar, a collection private/shared toggle, and the
  `/invite/[token]` accept page. Tests: `tests/test_collection_visibility.py`,
  `tests/test_team_management.py`. Migrations `0010`–`0012` (re-run `npx supabase db
  reset` to apply).

### D. Production & ops *(track, not a feature — do last)*
- **Deploy** (see step 6): Vercel (frontend) · Railway/Fly (FastAPI + ARQ worker) ·
  Supabase (DB/Storage/Auth) · Upstash (Redis). Spans four services — its own milestone.
- **Quotas / rate limiting**, **usage analytics** (queries/docs/tokens per org), and
  **programmatic API keys** for headless access.

### Recommended order
1. ✅ Saved conversations — unblocks feedback + export.
2. ✅ Answer feedback + doc summaries (Area C, ride on #1).
3. ✅ More file types + multi-line highlight merge (low-risk quality wins).
4. ✅ Area A retrieval & answer quality: local reranker (CPU, opt-in by install) +
   table-aware chunking. Remaining: OCR (after Tesseract is wired).
5. Deploy + ops track.
