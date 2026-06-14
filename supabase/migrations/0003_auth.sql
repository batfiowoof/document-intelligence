-- Document Intelligence — Auth wiring (Phase 2, step 3)
--
-- Maps each Supabase Auth user to an org and surfaces that org_id as a JWT claim
-- so the existing tenant-resolution path keeps working unchanged:
--
--   GoTrue puts `auth.users.raw_app_meta_data` into the access token's
--   `app_metadata` claim  ->  backend `get_org_id` reads `app_metadata.org_id`
--   ->  `org_connection(org_id)` sets the RLS GUC (see 0002_rls.sql).
--
-- On signup we (1) create a personal org, (2) add an `org_members` row, and
-- (3) merge `{"org_id": ...}` into the new user's `raw_app_meta_data`.
--
-- WHY A *BEFORE* INSERT TRIGGER: writing the claim onto the row as it is first
-- inserted guarantees the very first access token GoTrue issues for the signup
-- already carries `org_id` (an AFTER-insert UPDATE can land after the token is
-- minted, so the first token would miss it and only a refresh would pick it up).
-- `new.id` is supplied by GoTrue in the INSERT, and `org_members.user_id` has no
-- FK back to auth.users, so inserting the membership here is safe.

-- The function only touches public.orgs / public.org_members and the NEW row, so
-- it is created unconditionally (works whether or not an `auth` schema exists).
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
    new_org_id uuid;
    org_name   text;
begin
    -- Name the org after the email local-part (fallback for empty/missing email).
    org_name := coalesce(nullif(split_part(coalesce(new.email, ''), '@', 1), ''), 'My')
                || '''s Org';

    insert into public.orgs (name) values (org_name) returning id into new_org_id;
    insert into public.org_members (user_id, org_id, role)
        values (new.id, new_org_id, 'owner');

    -- Merge org_id into raw_app_meta_data, preserving GoTrue's provider fields.
    new.raw_app_meta_data :=
        coalesce(new.raw_app_meta_data, '{}'::jsonb)
        || jsonb_build_object('org_id', new_org_id);

    return new;
end;
$$;

-- The trigger lives on auth.users, which only exists in the full Supabase stack.
-- Guard it so the Supabase-CLI-free docker-compose DB (plain pgvector, no `auth`
-- schema) still applies this migration cleanly — there the trigger is simply
-- skipped and the Dev Org seed (0001) plus AUTH_REQUIRED=false carry dev.
do $$
begin
    if exists (select 1 from information_schema.schemata where schema_name = 'auth') then
        execute 'drop trigger if exists on_auth_user_created on auth.users';
        execute 'create trigger on_auth_user_created '
             || 'before insert on auth.users '
             || 'for each row execute function public.handle_new_user()';
    end if;
end
$$;
