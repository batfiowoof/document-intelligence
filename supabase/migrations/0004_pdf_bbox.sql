-- Document Intelligence — PDF coordinate highlighting (Phase 2, step 5)
--
-- Phase 1 highlighted a character range in the plain extracted text. For PDFs we
-- now also store the on-page bounding boxes so the frontend can highlight the
-- exact region over the rendered PDF.
--
-- Both columns are additive and nullable: no re-embedding, and rows ingested
-- before this migration (or docx/txt, which have no page geometry) keep NULL and
-- fall back to the plain-text highlight. RLS already covers chunks/documents via
-- the FOR ALL org_isolation policy (0002_rls.sql) and app_user already holds the
-- needed DML grants, so neither needs changing here.

-- Highlight rectangles for the chunk's char range:
--   [{"page": <int>, "rect": [x0, y0, x1, y1]}, ...]   (PDF points, top-left origin)
alter table chunks add column if not exists bbox jsonb;

-- Per-page dimensions in PDF points, for the frontend point->pixel transform:
--   {"<page>": [width, height], ...}
alter table documents add column if not exists page_dims jsonb;
