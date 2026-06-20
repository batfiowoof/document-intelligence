-- Document Intelligence — Hybrid retrieval (keyword + vector)
--
-- Dense vector search (bge-m3 cosine) ranks conceptual prose well but misses
-- exact-token facts — phone numbers, emails, names, dates, IDs — where the
-- query words barely embed against the surrounding text. We add a full-text
-- index so a lexical search can run alongside the vector search; the two result
-- lists are fused (Reciprocal Rank Fusion) in app/rag/retrieval.py, and keyword
-- hits bypass the vector relevance floor (that's the recall fix).
--
-- 'simple' config (no stemming, no stopword list) is language-agnostic, so both
-- English and Bulgarian content tokenize. The query side ORs the question's
-- significant terms (app/rag/retrieval.py) for recall — 'simple' would otherwise
-- keep stopwords and AND them, matching nothing.
--
-- Additive: the column is GENERATED from existing `content`, so the ALTER
-- backfills every existing chunk (no re-ingest, no re-embedding). RLS already
-- covers chunks via the FOR ALL org_isolation policy (0002_rls.sql) and app_user
-- already holds the needed grants, so neither changes here.

alter table chunks
    add column if not exists content_tsv tsvector
    generated always as (to_tsvector('simple', content)) stored;

create index if not exists chunks_content_tsv_idx on chunks using gin (content_tsv);
