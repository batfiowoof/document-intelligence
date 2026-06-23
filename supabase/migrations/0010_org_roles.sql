-- Document Intelligence — org roles + member/org access (Team management)
--
-- `org_members.role` existed from 0001 but was free text and unused beyond the
-- signup trigger writing 'owner'. This migration:
--   1. constrains role to a known set ('owner','member','viewer');
--   2. grants app_user RLS-scoped DML on org_members so a member can manage their
--      *own* org's membership (bounded by the org_isolation policy on app.org_id);
--   3. adds SECURITY DEFINER helpers for the operations that can't use an
--      org-scoped policy — membership verification (runs *before* any org GUC is
--      set) and the org switcher (spans multiple orgs).
--
-- The DEFINER pattern mirrors handle_new_user (0003): the function runs as its
-- owner (postgres), bypassing RLS, and only touches public.orgs / org_members.

-- ---------- Constrain role ----------
-- Backfill any legacy/free-text roles before adding the CHECK so it can't fail on
-- existing data (signup writes 'owner'; the dev seed has no members).
update org_members set role = 'member'
    where role not in ('owner', 'member', 'viewer');

do $$
begin
    if not exists (
        select 1 from pg_constraint where conname = 'org_members_role_check'
    ) then
        alter table org_members
            add constraint org_members_role_check
            check (role in ('owner', 'member', 'viewer'));
    end if;
end
$$;

-- ---------- Grants + RLS ----------
-- app_user gets DML on org_members, bounded by org_isolation to the active org
-- (app.org_id). Cross-org reads/writes (membership verification, invite accept,
-- the org switcher) can't use this org-scoped policy, so they go through the
-- SECURITY DEFINER functions below.
grant select, insert, update, delete on org_members to app_user;

alter table org_members enable row level security;
drop policy if exists org_isolation on org_members;
create policy org_isolation on org_members
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);

-- ---------- SECURITY DEFINER helpers ----------
-- Membership + role lookup used at request setup, before any org GUC is set, to
-- verify the caller belongs to the org they selected (X-Org-Id). NULL = not a
-- member (the API turns that into a 403).
create or replace function public.user_role(p_user_id uuid, p_org_id uuid)
returns text
language sql
security definer
set search_path = public
stable
as $$
    select role from org_members where user_id = p_user_id and org_id = p_org_id;
$$;

-- The orgs a user belongs to (for the org switcher), oldest membership first.
create or replace function public.list_user_orgs(p_user_id uuid)
returns table (org_id uuid, name text, role text)
language sql
security definer
set search_path = public
stable
as $$
    select o.id, o.name, m.role
    from org_members m
    join orgs o on o.id = m.org_id
    where m.user_id = p_user_id
    order by o.created_at;
$$;

grant execute on function public.user_role(uuid, uuid) to app_user;
grant execute on function public.list_user_orgs(uuid) to app_user;
