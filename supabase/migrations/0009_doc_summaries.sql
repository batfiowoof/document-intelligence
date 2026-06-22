-- Document Intelligence — document summaries + suggested questions (Next-wave #2)
--
-- A worker post-ingest step asks the local LLM for a 2-3 sentence summary and 3
-- starter questions, stored here and shown in the viewer. Additive + nullable
-- (like 0004_pdf_bbox / 0005_ingestion_progress): no re-embedding, and docs
-- ingested before this change simply have NULLs (no summary panel) until a
-- re-ingest (scripts.reingest_all) regenerates them.
--
-- No grant/RLS change: `documents` already has the app_user grant + org_isolation
-- policy from 0001/0002, and these columns ride on the existing row.

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS summary text,
    -- jsonb array of strings (3 starter questions), mirroring how chunks.citations
    -- / documents.page_dims store jsonb the queries layer json.dumps/loads.
    ADD COLUMN IF NOT EXISTS suggested_questions jsonb;
