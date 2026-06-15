-- Document Intelligence — ingestion progress (Phase 2, smaller follow-up)
--
-- Phase 1 surfaced only the coarse status (pending|processing|ready|failed). This
-- adds a 0-100 progress value the worker updates as it moves through parse →
-- embed → store, so the UI can show a progress bar instead of an indefinite
-- spinner. Nullable/default 0; additive, no backfill needed. RLS + app_user
-- grants already cover documents (0002_rls.sql).

alter table documents add column if not exists progress smallint not null default 0;
