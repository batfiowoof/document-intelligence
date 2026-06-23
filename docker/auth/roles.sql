-- Roles + auth schema that GoTrue's migrations expect, mirroring Supabase's own
-- bootstrap. Runs ONCE (via the db-init-roles one-shot) before GoTrue starts, so
-- GoTrue can connect as supabase_auth_admin and create auth.users etc. Idempotent.

do $$
begin
  if not exists (select from pg_roles where rolname = 'anon') then
    create role anon nologin noinherit;
  end if;
  if not exists (select from pg_roles where rolname = 'authenticated') then
    create role authenticated nologin noinherit;
  end if;
  if not exists (select from pg_roles where rolname = 'service_role') then
    create role service_role nologin noinherit bypassrls;
  end if;
  if not exists (select from pg_roles where rolname = 'supabase_auth_admin') then
    create role supabase_auth_admin login password 'root' noinherit createrole;
  end if;
end
$$;

grant anon, authenticated, service_role to supabase_auth_admin;
create schema if not exists auth authorization supabase_auth_admin;
grant usage on schema auth to postgres, anon, authenticated, service_role;
alter role supabase_auth_admin set search_path = auth, public;
