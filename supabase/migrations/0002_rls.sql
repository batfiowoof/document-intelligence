-- Document Intelligence — Row-Level Security (Phase 2, step 2)
--
-- Phase 1 relied on every query carrying a `WHERE org_id = $1` clause. That is
-- defense-in-depth, not isolation: one missing clause leaks across tenants. This
-- migration enforces isolation at the database layer.
--
-- KEY FACT: RLS is silently bypassed for superusers and for a table's owner. The
-- Phase 1 backend connected as the `postgres` superuser, so policies alone would
-- do nothing. We therefore create a dedicated, non-superuser, non-owner role
-- (`app_user`) that the API and worker connect as. Tables stay owned by
-- `postgres`, so policies are enforced against `app_user` (no FORCE needed).
--
-- The backend sets a per-request GUC `app.org_id` (transaction-local) and the
-- policies key off it. `current_setting('app.org_id', true)` returns NULL when
-- the GUC is unset, so an unscoped connection sees/affects no rows (fail-closed).

-- ---------- App role ----------
-- CREATE ROLE is not idempotent; guard it so re-running the migration is safe.
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'app_user') then
        create role app_user login password 'app_user';
    end if;
end
$$;

grant usage on schema public to app_user;
-- Least privilege: the pooled role only touches the three tenant tables. It has
-- no rights on orgs/org_members (FK validation runs as the table owner, so
-- inserts still work without SELECT on the parent).
grant select, insert, update, delete on collections to app_user;
grant select, insert, update, delete on documents   to app_user;
grant select, insert, update, delete on chunks       to app_user;

-- ---------- Enable RLS ----------
alter table collections enable row level security;
alter table documents   enable row level security;
alter table chunks      enable row level security;

-- ---------- Policies ----------
-- One FOR ALL policy per table: USING filters reads/updates/deletes to the
-- current org, WITH CHECK blocks writing rows for any other org. Casting through
-- ::uuid means a malformed/empty GUC errors loudly rather than matching nothing
-- silently; an *unset* GUC is NULL and matches nothing (fail-closed).
-- DROP-before-CREATE keeps this migration re-runnable (PG16 has no
-- CREATE POLICY ... IF NOT EXISTS), matching 0001's idempotent convention.
drop policy if exists org_isolation on collections;
create policy org_isolation on collections
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);

drop policy if exists org_isolation on documents;
create policy org_isolation on documents
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);

drop policy if exists org_isolation on chunks;
create policy org_isolation on chunks
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);
