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
backend/app/worker.py   ARQ ingestion worker (Redis-backed; replaced BackgroundTasks)
```

Data flow:
`upload → store + documents row (pending) → enqueue ARQ ingest job (Redis) →
worker: parse → detect headings → build section tree → chunk per section (char
offsets + page) → embed breadcrumb+text (bge-m3) → sections + chunks rows →
status=ready`
`query → embed question → pgvector top-k (org-scoped) → expand each hit to its
section → numbered context → qwen2.5 streams prose with [n] markers → SSE →
frontend resolves [n] to stored chunk metadata → highlight`

## Citation mechanism (load-bearing — do not "improve" into structured output)

The LLM **only emits inline `[n]` markers** referencing numbered context chunks.
It never produces character offsets, quotes, page numbers, or filenames — those
are computed at **ingestion time** and stored on each `chunks` row
(`page`, `char_start`, `char_end` into `documents.extracted_text`, plus optional
`bbox` rects for PDFs). The frontend resolves each `[n]` against that stored
metadata to highlight — char ranges over the text view, or bbox rects over the
rendered PDF (Phase 2, step 5).

Why: a local 7–14B model hallucinates offsets, and JSON-schema structured output
can't be parsed until complete — which breaks token streaming. Inline markers
stream as plain text and degrade gracefully. This is a deliberate deviation from
the original "structured output for citations" spec.

## Hierarchical chunking (also load-bearing — read `docs/hierarchical-rag.md`)

Documents are parsed into a **section tree** (H1>H2>H3, depth ≤ 3) before
chunking; each chunk belongs to one section and inherits its parents' breadcrumb.
`CHUNK_STRATEGY=flat|hierarchical` selects the strategy; `flat` is the original
single-window-list behaviour and stays supported (`chunks.section_id` is
nullable, and every chunk read `LEFT JOIN`s sections).

Three rules that must not be "simplified" away:

1. **The breadcrumb goes into the embedded text only, never into
   `chunks.content`.** `chunk_hierarchical` emits a separate `embed_text` field
   for this. Writing the prefix into `content` would break
   `content == extracted_text[char_start:char_end]` and shift every stored
   citation offset.
2. **Query-time section expansion (`app/rag/expand.py`) never mutates
   `char_start`/`char_end`/`page`/`bbox`.** It adds a `passage_text` field — what
   the LLM reads — and leaves the citation pointing at the precise child range.
   This is the deliberate deviation from parent-document/auto-merging retrieval,
   which returns the *parent* as the cited node and would turn every highlight
   into a page-sized blob. Asserted in `tests/test_expand.py`.
3. **Expansion is capped** (`EXPAND_MAX_CHARS` per passage, `CONTEXT_MAX_CHARS`
   total). The usual ratio-only merge rule has no absolute cap, which is how
   merging cascades into handing a 7B an entire chapter.

Heading detection degrades by source: markdown ATX and docx styles are exact, a
PDF outline (`get_toc()`) is near-exact, and the PDF font-size heuristic is the
only guess — deliberately conservative, because a wrong breadcrumb gets embedded
and is worse than none. A document with no detectable headings gets a single
synthetic root section, so no downstream code has a "flat document" branch.

Changing `CHUNK_STRATEGY` or `EMBED_BREADCRUMB` requires
`python -m scripts.reingest_all --all` to affect existing documents.

## Conventions

- **Backend is async end-to-end.** Use `async def`, `httpx` for external calls
  (Ollama), `asyncpg` for the DB. No sync DB drivers.
- **Every query is scoped by `org_id`.** All data-access functions in
  `backend/app/db/queries.py` take `org_id` and run inside
  `database.org_connection(org_id)`, which sets the transaction-local
  `app.org_id` GUC that Postgres RLS keys off (migration `0002_rls.sql`). RLS —
  not the WHERE clause — is the isolation boundary; the app connects as the
  limited `app_user` role (NOT the `postgres` superuser, which bypasses RLS). The
  explicit `WHERE org_id = $1` clauses remain as defense-in-depth.
- **Embedding dimension (1024 for bge-m3) is a migration constant.** Changing the
  embed model means changing `vector(1024)` in the migration and re-embedding
  everything. The `chunks.embedding` index is HNSW + cosine.
- Pydantic schemas live in `backend/app/schemas/`. SSE events: `citations`
  (first), then `token` deltas, then `done`.

## Frontend design system

Style direction: **minimal professional** — neutral surfaces, a single indigo
accent, restrained borders/shadows, IDE-like calm. Geist sans (UI) + Geist mono
(document text). The frontend uses Tailwind v4 **plus** semantic design tokens and
a small set of in-house primitives (not "raw Tailwind utilities only").

For any frontend UI work, consult the `ui-ux-pro-max` skill for style, color,
typography, and accessibility guidance, and keep changes consistent with the
tokens and primitives below.

- **Semantic color tokens drive everything.** Defined as CSS vars in
  `app/globals.css` (`:root` = light, `.dark` = dark) and mapped into Tailwind via
  `@theme inline`. Use the token utilities — `bg-surface`, `bg-background`,
  `bg-surface-muted`, `border-border`, `text-foreground`, `text-muted-foreground`,
  `bg-accent`/`text-accent-foreground`, `bg-citation`/`text-citation-foreground`,
  `bg-highlight`/`text-highlight-foreground`, and `text-success|warning|danger`.
  **Do not** hardcode `neutral-*`/`blue-*`/`yellow-*` in components; add a token if
  one is missing so both themes and contrast stay consistent.
- **Dark mode is class-based** (`html.dark`), toggled by `ThemeToggle` (light /
  dark / system, persisted in `localStorage` under `theme`). A blocking inline
  script in `layout.tsx` `<head>` sets the class before paint to avoid FOUC; `html`
  has `suppressHydrationWarning` because of it. The `dark:` variant is wired via
  `@custom-variant dark` in `globals.css`, **not** `prefers-color-scheme`.
- **Primitives live in `app/components/ui/`**: `Button`, `IconButton` (enforces an
  `aria-label`), `Spinner`, `Skeleton`, `Toast` (`ToastProvider` + `useToast`,
  `aria-live`, auto-dismiss), and `cn` (clsx wrapper). Prefer these over bespoke
  markup. Surface async failures through `useToast`, not silent `catch {}`.
- **Icons: `lucide-react` only** (consistent stroke, no emoji). **Motion:
  `framer-motion`**, kept to ≤300ms transform/opacity, and every animation must
  branch on `useReducedMotion()` (plus a global `prefers-reduced-motion` CSS reset).
- **Responsive shell** (`app/page.tsx`): three panes (sidebar | chat | viewer) via
  CSS grid at `lg+`; below `lg` the sidebar becomes a slide-in drawer (hamburger in
  a mobile top bar) and chat/viewer become switchable Chat/Source tabs. Clicking a
  citation calls `onCite`, which sets `highlight` **and** switches to the Source tab.
  Use `h-dvh`/`min-h-dvh`, never `h-screen`.
- **Accessibility is load-bearing:** `focus-visible` rings on all interactives,
  `aria-label` on icon-only buttons, the streaming answer region is `aria-live`,
  error toasts use `role="alert"`. Keep token color pairs at ≥4.5:1 in both themes.
- The citation mechanism is unchanged: `[n]` markers still stream as plain text and
  resolve against stored chunk metadata (see the "Citation mechanism" section). The
  redesign only restyled the `[n]` chips and the highlight — it did not touch the
  marker protocol.

## Running locally

Prerequisites: Docker Desktop running, Ollama running (`ollama serve`) with
`bge-m3` and `qwen2.5:14b` pulled, Node 20+, Python 3.11+.

```powershell
# 1. Database (Postgres + pgvector via local Supabase)
npx supabase start          # first run pulls Docker images
npx supabase db reset       # applies supabase/migrations/*.sql (seeds Dev Org)

# 2. Redis (backs the ARQ ingestion queue)
docker run -d --name docintel-redis -p 6379:6379 redis:7-alpine

# 3. Backend API  (http://localhost:8000, docs at /docs)
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --app-dir backend

# 4. Ingestion worker  (must be running for uploads to be processed)
cd backend; .venv\Scripts\python.exe -m arq app.worker.WorkerSettings

# 5. Frontend  (http://localhost:3000)
cd frontend; npm run dev

# RLS tenant-isolation tests (DB must be up with 0002_rls.sql applied)
backend\.venv\Scripts\python.exe -m pytest -q --rootdir backend backend/tests
```

Config: copy `backend/.env.example` to `backend/.env`. The default
`DATABASE_URL` connects as the limited `app_user` role (created by
`0002_rls.sql`) on local Supabase (port 54322) so RLS is enforced;
`ADMIN_DATABASE_URL` is the `postgres` superuser DSN used only by tooling/tests.
`REDIS_URL` matches the Redis container above. `DEV_ORG_ID` matches the seeded
org so Phase 1 runs without auth. Uploads are ingested by the **worker**, not the
API — if no worker is running, documents stay `pending`. After pulling RLS
changes, re-run `npx supabase db reset` so `0002_rls.sql` (the `app_user` role)
is applied, or the app can't connect.

## Running with Docker

`docker-compose.yml` (repo root) runs the whole app — **except Ollama** — in
containers. There are per-service Dockerfiles in `backend/` and `frontend/`.

```powershell
# Host Ollama must be running with bge-m3 + qwen2.5:3b pulled (uses your GPU).
ollama serve
docker compose up --build      # db + redis + backend(:8000) + worker + frontend(:3000)
```

- **db** — `pgvector/pgvector:pg16`. `supabase/migrations/*.sql` is mounted into
  `/docker-entrypoint-initdb.d`, so the schema + Dev Org seed apply automatically
  on first run (empty volume only). The plain migration is Supabase-CLI-free; the
  full Supabase stack (Auth/Storage) is still a Phase 2 concern. Host port 54322
  matches the default `DATABASE_URL`, so host-run tooling hits the same DB.
- **redis** — `redis:7-alpine` on `:6379`, backs the ARQ ingestion queue. Exposed
  to the host so a host-run API/worker can share it.
- **backend** — `python:3.11-slim`, uvicorn on `:8000`; reaches the DB at
  `db:5432` and Redis at `redis:6379`. Enqueues ingestion jobs (no in-process
  ingestion). Uploads persist in the `backend-storage` volume (`/app/_storage`).
- **worker** — reuses the **backend** image (`command: arq app.worker.WorkerSettings`),
  shares the `backend-storage` volume so it reads uploaded files from disk, and
  runs the parse→chunk→embed→store pipeline off the Redis queue. The shared volume
  is only needed for `STORAGE_BACKEND=local` (the compose default); with
  `STORAGE_BACKEND=supabase` the worker downloads bytes from Supabase Storage and
  the volume is unnecessary.
- **frontend** — multi-stage Next.js **standalone** image (`output: "standalone"`
  in `next.config.ts`). `NEXT_PUBLIC_API_URL` is a **build arg** baked into the
  client bundle — it must be the browser-facing URL (`http://localhost:8000`),
  not the `backend` service name, because `streamQuery` runs in the browser.
- **Ollama** — not containerized by default so it can use the host GPU; the
  backend reaches it via `host.docker.internal`. To run it in a container instead:
  `docker compose --profile ollama up`, then set `OLLAMA_BASE_URL=http://ollama:11434`
  (root `.env`) and `docker compose exec ollama ollama pull qwen2.5:3b` / `bge-m3`.

Override any backend setting via a root `.env` (e.g. `LLM_MODEL`, `TOP_K`).

The plain `docker-compose.yml` above is **login-free** (its own pgvector DB,
`AUTH_REQUIRED=false`) — it has no auth server.

## Running with auth on (one command)

`docker-compose.yml` can't do auth (no GoTrue). To run the full stack **with
login**, use the wrapper, which puts the local Supabase CLI (DB + GoTrue,
ES256/JWKS — the prod signing path) under the app containers:

```powershell
ollama serve                 # host, GPU — with bge-m3 + qwen2.5:3b pulled
./dev-up.ps1                 # supabase start + db reset + docker compose up (auth)
# ... work at http://localhost:3000 (login required) ...
./dev-down.ps1               # stop app containers + supabase   (-Volumes wipes uploads)
```

- `dev-up.ps1` starts a **slimmed** Supabase (keeps Postgres + GoTrue; drops
  storage/studio/realtime/etc. — storage-api is flaky on Windows, so storage is
  local-disk here), runs `supabase db reset` (applies `0001..0005` + the signup
  trigger), reads the anon key from `supabase status`, then brings up
  `docker-compose.dev-supabase.yml`.
- `docker-compose.dev-supabase.yml` runs **only** the app services (redis +
  backend + worker + frontend) pointed at the host Supabase via
  `host.docker.internal` (DB `:54322`, JWKS `:54321`), with `AUTH_REQUIRED=true`
  and `STORAGE_BACKEND=local`. The frontend image bakes
  `NEXT_PUBLIC_SUPABASE_URL`/`_ANON_KEY`/`_AUTH_REQUIRED` so the login gate is on.
- Sign up (email auto-confirmed locally) → the trigger creates a personal org and
  stamps `org_id` into the JWT → every request is org-scoped by RLS.

### Auth on without the CLI/script (compose-only)

`docker-compose.auth.yml` is an overlay that adds auth to the plain compose stack
**without** the Supabase CLI or `dev-up.ps1` — useful for testing team/invite flows
with a single `docker compose` command:

```powershell
ollama serve
docker compose down -v                                            # fresh DB volume (first time)
docker compose -f docker-compose.yml -f docker-compose.auth.yml up --build
# ... work at http://localhost:3000 (login required) ...
```

- Adds a containerized **GoTrue** issuing **HS256** tokens (verified by the
  backend's HS256 branch against a shared `SUPABASE_JWT_SECRET` — no JWKS), an
  **nginx** gateway on `:54321` mapping `/auth/v1/*` → GoTrue (Kong's job in full
  Supabase), and two one-shots: `db-init-roles` (creates the roles + `auth` schema
  GoTrue needs) and `auth-init` (attaches the signup trigger + applies the team
  migrations `0010–0012` once `auth.users` exists). Support files live in
  `docker/auth/`.
- Shared secret + demo anon key default to the well-known Supabase local values;
  override with `AUTH_JWT_SECRET` / `AUTH_ANON_KEY` in a root `.env`.
- **Tradeoff vs `dev-up.ps1`:** HS256 here vs **ES256/JWKS** (the prod signing
  path) there. Use this for convenience; use `dev-up.ps1` to mirror prod signing.

## Phase 1 (current) vs Phase 2

- **Phase 1 (built):** local-disk file storage, dev-org fallback auth, char-range
  highlighting over extracted text. No RLS, no reranker.
- **Phase 2 (in progress):** ARQ + Redis ingestion worker (**done**, local —
  `backend/app/worker.py`); Postgres RLS multi-tenant isolation (**done**, local
  — `0002_rls.sql` + `database.org_connection` + `tests/test_rls_isolation.py`);
  Supabase Storage + Auth (**done**, local — `backend/app/core/storage.py` with
  `STORAGE_BACKEND`, `0003_auth.sql` signup trigger → `org_id` JWT claim,
  `AuthProvider`/login gate, `AUTH_REQUIRED` to make the JWT mandatory);
  **Cohere reranker** (**done**, local/opt-in — `backend/app/rag/rerank.py`,
  off by default, falls back to vector order on any error); **PDF coordinate
  (bbox) highlighting** over the rendered PDF (**done**, local —
  `0004_pdf_bbox.sql` + single-pass parser bboxes + `react-pdf` viewer); still
  planned: prod Redis (Upstash) + hosting.

## Key files

- `backend/app/core/ollama.py` — Ollama embed + streaming chat client
- `backend/app/ingestion/{parser,chunker,pipeline}.py` — parse→chunk→embed
- `backend/app/ingestion/headings.py` — heading detection (TOC / styles / ATX / fonts)
- `backend/app/ingestion/sections.py` — headings → nested parent/child section tree
- `backend/app/rag/expand.py` — small-to-big: expand a hit to its section, capped
- `supabase/migrations/0013_hierarchical_sections.sql` — `sections` + `chunks.section_id`
- `frontend/app/components/Outline.tsx` — document chapter tree in the viewer
- `backend/scripts/seed_demo.py` — 4-department demo corpus (`scripts/demo_corpus.py`)
- `docs/hierarchical-rag.md` — how the hierarchy works + `docs/diagrams/*.excalidraw`
- `backend/app/worker.py` — ARQ `WorkerSettings` + `ingest` task (Redis queue)
- `backend/app/core/storage.py` — pluggable object storage (local disk | Supabase)
- `backend/app/core/auth.py` — org_id from JWT `app_metadata` (mandatory if `AUTH_REQUIRED`)
- `backend/app/rag/{retrieval,prompt}.py` — top-k search + cited-answer prompt
- `backend/app/rag/rerank.py` — optional Cohere Rerank (opt-in, graceful fallback)
- `backend/app/rag/highlight.py` — narrows a citation to its most relevant sentence
- `backend/app/api/query.py` — SSE streaming endpoint
- `backend/app/db/queries.py` — org-scoped data access (incl. vector search)
- `backend/app/db/database.py` — asyncpg pool + `org_connection` (sets RLS GUC)
- `supabase/migrations/0001_init.sql` — schema, HNSW index, dev seed
- `supabase/migrations/0002_rls.sql` — `app_user` role + RLS policies (Phase 2)
- `supabase/migrations/0003_auth.sql` — signup trigger → org + `org_id` JWT claim
- `supabase/migrations/0004_pdf_bbox.sql` — `chunks.bbox` + `documents.page_dims` (Phase 2)
- `supabase/migrations/0005_ingestion_progress.sql` — `documents.progress` (0–100)
- `frontend/app/components/PdfView.tsx` — react-pdf viewer + bbox highlight overlay
- `backend/tests/test_rls_isolation.py` — tenant-isolation tests (run as `app_user`)
- `frontend/app/lib/supabase.ts` — browser Auth client + `authHeaders()`
- `frontend/app/components/{AuthProvider,AuthGate}.tsx` — session context + login gate
- `frontend/app/globals.css` — design tokens, class-based dark mode, keyframes
- `frontend/app/layout.tsx` — fonts, no-FOUC theme script, `ToastProvider`
- `frontend/app/page.tsx` — responsive shell (3-pane grid → drawer + tabs)
- `frontend/app/components/ui/` — primitives (Button, Toast, Skeleton, etc.)
- `frontend/app/components/{Sidebar,Chat,DocumentViewer}.tsx` — the three panes
