-- Document Intelligence — per-collection visibility (private vs shared) (Team mgmt)
--
-- With multi-member orgs, a collection should be able to stay private to its
-- creator or be shared with the whole org. We add `owner_id` + `visibility` to
-- collections (and `owner_id` to documents for parity), and refine the collections
-- RLS policy so a member sees shared collections and their own private ones.
--
-- Documents/chunks keep the org-only policy at the DB layer; their *per-collection*
-- visibility is enforced in queries.py via an EXISTS against this refined
-- collections policy (a document in a private collection a user can't see is
-- filtered out of lists, retrieval, and the file/highlight endpoints). Additive
-- and nullable — existing collections default to 'shared', so nothing is hidden by
-- the upgrade and no re-embedding is needed.

alter table collections add column if not exists owner_id uuid;
alter table collections add column if not exists visibility text not null default 'shared';
do $$
begin
    if not exists (
        select 1 from pg_constraint where conname = 'collections_visibility_check'
    ) then
        alter table collections
            add constraint collections_visibility_check
            check (visibility in ('private', 'shared'));
    end if;
end
$$;

alter table documents add column if not exists owner_id uuid;

-- Refine the collections policy. `app.user_id` is the per-request GUC set alongside
-- `app.org_id` by org_connection. `nullif(current_setting('app.user_id', true), '')`
-- is NULL when the GUC is unset/empty, so `owner_id = NULL` is NULL → private rows
-- are hidden (fail-closed). WITH CHECK stays org-only (a member may create either
-- visibility; queries.py stamps owner_id = the acting user).
drop policy if exists org_isolation on collections;
create policy org_isolation on collections
    for all
    using (
        org_id = current_setting('app.org_id', true)::uuid
        and (
            visibility = 'shared'
            or owner_id = nullif(current_setting('app.user_id', true), '')::uuid
        )
    )
    with check (org_id = current_setting('app.org_id', true)::uuid);
