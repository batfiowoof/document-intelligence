-- Document Intelligence — Hierarchical (parent/child chapter) sections
--
-- Until now a document was a flat list of chunks: each chunk knew its page and
-- its char range into `documents.extracted_text`, and nothing else. There was no
-- notion of *where in the document's argument* a chunk sits — no chapter, no
-- section, no parent. That is enough to answer "what does page 12 say"; it is not
-- enough for a single-point-of-information system where a passage pulled out of a
-- 200-page handbook has to announce that it is "Benefits > Leave > Parental
-- Leave", not just "page 12".
--
-- This migration adds a per-document section tree. Each section is one heading
-- (H1..H3) and the body text under it; `parent_id` makes a child section point at
-- its parent chapter, and `path` denormalizes the ancestor titles into a
-- ready-to-render breadcrumb. Chunks then hang off a section.
--
-- MODELLING CHOICE: adjacency list (`parent_id`) + a denormalized `path`, NOT
-- ltree. Depth is bounded at 3 by the ingestion code, so ancestor queries never
-- need a recursive CTE — one join gets the parent, and `path` covers display and
-- prefix filtering (`path like 'Benefits > %'`). ltree's GiST index buys nothing
-- at this depth and makes subtree moves rewrite every descendant.
--
-- `chunks.section_id` is NULLABLE ON PURPOSE. Documents ingested before this
-- migration keep working untouched, and the flat chunker (CHUNK_STRATEGY=flat)
-- still produces section-less chunks. Every read path LEFT JOINs sections, so a
-- null section degrades to "no breadcrumb", never to "no result".
--
-- ON DELETE SET NULL (not cascade) for that FK is what makes re-ingest safe: the
-- pipeline deletes chunks, then sections, then re-inserts both. A cascade would
-- make the delete order load-bearing.
--
-- RLS: a new table is INVISIBLE to the app without BOTH an explicit grant to
-- `app_user` AND its own policy — the app connects as a non-owner, non-superuser
-- role (see 0002_rls.sql). Both are below. New *columns* on `chunks` need
-- neither; they inherit the existing chunks policy.
--
-- This migration does not depend on `auth.users`, so it does NOT need adding to
-- the re-apply loop in docker/auth/init.sh.

-- ---------- Sections ----------
create table if not exists sections (
    id           uuid primary key default gen_random_uuid(),
    document_id  uuid not null references documents(id) on delete cascade,
    org_id       uuid not null references orgs(id) on delete cascade,
    -- NULL for the synthetic document root (level 0). Every heading-derived
    -- section has a parent, because the root always exists.
    parent_id    uuid references sections(id) on delete cascade,
    level        smallint not null,  -- 0 = synthetic document root, 1..3 = H1..H3
    ordinal      int not null,       -- document order, contiguous from 0
    title        text not null,
    -- Ancestor titles joined with " > ", e.g. 'Benefits > Leave > Parental Leave'.
    -- Denormalized so the breadcrumb needs no recursion at query time, and so the
    -- ingestion pipeline can prepend it to the *embedded* text (never to
    -- chunks.content — see the byte-exact invariant in app/ingestion/chunker.py).
    path         text not null,
    page         int not null,
    -- Bounds into documents.extracted_text: [char_start, char_end) covers the
    -- heading and everything under it, up to the next same-or-shallower heading.
    -- Same coordinate space as chunks.char_start/char_end, which is what lets
    -- retrieval expand a chunk to its enclosing section at prompt-build time.
    char_start   int not null,
    char_end     int not null,
    created_at   timestamptz not null default now()
);

create index if not exists idx_sections_org      on sections(org_id);
create index if not exists idx_sections_document on sections(document_id);
create index if not exists idx_sections_parent   on sections(parent_id);

-- ---------- Chunk -> section link ----------
alter table chunks add column if not exists section_id uuid
    references sections(id) on delete set null;
create index if not exists idx_chunks_section on chunks(section_id);

-- ---------- Grants + RLS ----------
-- Same shape as 0002_rls.sql: least-privilege grant to the pooled app role, then
-- one FOR ALL policy keyed on the transaction-local `app.org_id` GUC. An unset
-- GUC is NULL and matches nothing (fail-closed).
grant select, insert, update, delete on sections to app_user;

alter table sections enable row level security;

drop policy if exists org_isolation on sections;
create policy org_isolation on sections
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);
