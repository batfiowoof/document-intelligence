# Document Intelligence

An AI document reader: upload documents, ask questions, and get **streamed
answers with clickable citations** that scroll to and highlight the exact source
passage. It's a RAG application over a pgvector store — multi-tenant, async
end-to-end, and able to run **fully locally** (Ollama for embeddings and the LLM;
Postgres + pgvector via Docker).

```
upload → parse → chunk → embed → store
  ask → retrieve top-k → LLM streams an answer with [n] markers → click [n] → highlight source
```

## Features

- **Streamed, cited answers.** The LLM emits inline `[n]` markers as it streams;
  the frontend resolves each marker against stored chunk metadata to highlight
  the source — a char range over extracted text, or coordinate (bbox) rectangles
  over a rendered PDF.
- **RAG over pgvector.** Documents are parsed, chunked (with page + char
  offsets), embedded with `bge-m3` (1024-dim, HNSW + cosine), and retrieved
  top-k per query. Optional Cohere reranking (opt-in, graceful fallback).
- **Multi-format ingestion.** PDF, DOCX, PPTX, XLSX, HTML, and plain text.
- **Async, queue-backed pipeline.** Uploads are ingested by an ARQ worker over a
  Redis queue, so the API stays responsive.
- **Multi-tenant isolation via Postgres RLS.** Every query is scoped by `org_id`
  through row-level security — the app connects as a limited role, not a
  superuser. Tenant-isolation tests live in `backend/tests/`.
- **Auth (optional).** Supabase Auth issues JWTs carrying an `org_id` claim;
  signup auto-provisions a personal org. Can be toggled off for local dev.
- **Polished UI.** Next.js App Router + Tailwind v4 with a minimal-professional
  design system, light/dark mode, accessibility, and a three-pane responsive
  shell (sidebar | chat | document viewer).

## Tech stack

| Layer      | Stack                                                              |
| ---------- | ------------------------------------------------------------------ |
| Frontend   | Next.js 16 (App Router), React 19, Tailwind v4, Zustand, react-pdf |
| Backend    | FastAPI (async), httpx, asyncpg, Pydantic, sse-starlette           |
| Worker     | ARQ + Redis                                                        |
| Database   | Postgres + pgvector (HNSW / cosine)                                |
| Models     | Ollama — `bge-m3` (embeddings) + `qwen2.5` (LLM)                    |
| Auth/Store | Supabase Auth + Storage (Phase 2; optional)                        |

## Repository layout

```
frontend/   Next.js — upload UI, SSE chat, document viewer w/ highlighting
backend/    FastAPI — ingestion pipeline, retrieval, SSE query endpoint
  app/worker.py   ARQ ingestion worker (Redis-backed)
supabase/   Postgres + pgvector migrations (schema, RLS, auth, bbox)
docker/     support files for the auth overlay (GoTrue + nginx)
```

## Quick start (local, no auth)

**Prerequisites:** Docker Desktop, [Ollama](https://ollama.com) running
(`ollama serve`) with `bge-m3` and a `qwen2.5` model pulled, Node 20+, Python
3.11+.

```powershell
# 1. Database — Postgres + pgvector via local Supabase (applies migrations, seeds Dev Org)
npx supabase start
npx supabase db reset

# 2. Redis — backs the ARQ ingestion queue
docker run -d --name docintel-redis -p 6379:6379 redis:7-alpine

# 3. Backend API  → http://localhost:8000  (docs at /docs)
copy backend\.env.example backend\.env
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --app-dir backend

# 4. Ingestion worker  (required — uploads stay `pending` without it)
cd backend; .venv\Scripts\python.exe -m arq app.worker.WorkerSettings

# 5. Frontend  → http://localhost:3000
cd frontend; npm install; npm run dev
```

Then open <http://localhost:3000>, upload a document, wait for it to reach
`ready`, and start asking questions.

## Running with Docker

`docker-compose.yml` runs the whole app — **except Ollama** — in containers
(db + redis + backend + worker + frontend). Ollama stays on the host so it can
use your GPU.

```powershell
ollama serve     # host, with bge-m3 + qwen2.5:3b pulled
docker compose up --build
```

The plain compose stack is **login-free**. To run with authentication, either
use `./dev-up.ps1` (Supabase CLI, ES256/JWKS — mirrors the production signing
path) or the `docker-compose.auth.yml` overlay (containerized GoTrue, HS256 — no
CLI needed). See [CLAUDE.md](CLAUDE.md) for the details and trade-offs.

## Configuration

Copy `backend/.env.example` to `backend/.env`. Key settings:

- `DATABASE_URL` — connects as the limited `app_user` role so RLS is enforced.
- `ADMIN_DATABASE_URL` — superuser DSN, used only by tooling/tests.
- `REDIS_URL` — the ARQ queue backend.
- `DEV_ORG_ID` — the seeded dev org (lets Phase 1 run without auth).
- `AUTH_REQUIRED` — makes the JWT mandatory.
- `STORAGE_BACKEND` — `local` (disk) or `supabase` (object storage).
- `LLM_MODEL`, `TOP_K`, `answer_max_tokens` — retrieval/generation tuning.

## Tests

```powershell
# RLS tenant-isolation tests (DB must be up with 0002_rls.sql applied)
backend\.venv\Scripts\python.exe -m pytest -q --rootdir backend backend/tests

# Frontend unit tests
cd frontend; npm test
```

## How citations work

The LLM **only** emits inline `[n]` markers referencing numbered context chunks
— it never produces offsets, quotes, page numbers, or filenames. Those are
computed at ingestion time and stored on each `chunks` row (`page`,
`char_start`, `char_end`, plus optional `bbox` rects for PDFs). The frontend
resolves each `[n]` against that stored metadata to highlight the source.

This is deliberate: a local 7–14B model hallucinates offsets, and JSON-schema
structured output can't be parsed until complete — which would break token
streaming. Inline markers stream as plain text and degrade gracefully.

## Further reading

- [CLAUDE.md](CLAUDE.md) — architecture, conventions, and run modes in depth.
- [ROADMAP.md](ROADMAP.md) — phases, what's built, and what's planned.
