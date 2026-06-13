-- Document Intelligence — initial schema (Phase 1)
-- org_id columns exist from day one so RLS (Phase 2) is a policy add, not a migration.

create extension if not exists vector;

-- ---------- Tenancy ----------
create table if not exists orgs (
    id          uuid primary key default gen_random_uuid(),
    name        text not null,
    created_at  timestamptz not null default now()
);

create table if not exists org_members (
    user_id     uuid not null,
    org_id      uuid not null references orgs(id) on delete cascade,
    role        text not null default 'member',
    primary key (user_id, org_id)
);

-- ---------- Collections ----------
create table if not exists collections (
    id          uuid primary key default gen_random_uuid(),
    org_id      uuid not null references orgs(id) on delete cascade,
    name        text not null,
    created_at  timestamptz not null default now()
);
create index if not exists idx_collections_org on collections(org_id);

-- ---------- Documents ----------
create table if not exists documents (
    id              uuid primary key default gen_random_uuid(),
    org_id          uuid not null references orgs(id) on delete cascade,
    collection_id   uuid references collections(id) on delete set null,
    filename        text not null,
    storage_path    text not null,
    mime            text,
    status          text not null default 'pending',  -- pending|processing|ready|failed
    page_count      int,
    error           text,
    extracted_text  text,   -- full parsed text; frontend renders + highlights against this
    created_at      timestamptz not null default now()
);
create index if not exists idx_documents_org on documents(org_id);
create index if not exists idx_documents_collection on documents(collection_id);

-- ---------- Chunks ----------
create table if not exists chunks (
    id            uuid primary key default gen_random_uuid(),
    document_id   uuid not null references documents(id) on delete cascade,
    org_id        uuid not null references orgs(id) on delete cascade,
    ordinal       int not null,
    page          int not null,
    char_start    int not null,   -- offset into documents.extracted_text (citation ground truth)
    char_end      int not null,
    content       text not null,
    embedding     vector(1024) not null,
    created_at    timestamptz not null default now()
);
create index if not exists idx_chunks_org on chunks(org_id);
create index if not exists idx_chunks_document on chunks(document_id);

-- HNSW (cosine) for vector similarity search.
create index if not exists idx_chunks_embedding
    on chunks using hnsw (embedding vector_cosine_ops);

-- ---------- Dev seed ----------
-- Matches DEV_ORG_ID in backend/.env so Phase 1 runs without auth wiring.
insert into orgs (id, name)
values ('00000000-0000-0000-0000-000000000001', 'Dev Org')
on conflict (id) do nothing;
