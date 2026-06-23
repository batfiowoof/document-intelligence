-- Document Intelligence — invitations (token-based invite links) (Team management)
--
-- An owner creates an invite (email + role) and shares the resulting link; the
-- invitee, once signed in, accepts it and is added to the org. No email/SMTP
-- infra — the token IS the capability. Mirrors the org-isolation RLS pattern so
-- invites are scoped to the owner's org; the accept step is SECURITY DEFINER
-- because the accepting user is not yet a member (the org policy would block the
-- org_members insert).

create table if not exists invitations (
    id          uuid primary key default gen_random_uuid(),
    org_id      uuid not null references orgs(id) on delete cascade,
    email       text not null,
    role        text not null default 'member' check (role in ('owner','member','viewer')),
    token       text not null unique,
    invited_by  uuid,
    status      text not null default 'pending' check (status in ('pending','accepted','revoked')),
    created_at  timestamptz not null default now(),
    accepted_at timestamptz
);
create index if not exists idx_invitations_org on invitations(org_id);
create index if not exists idx_invitations_token on invitations(token);

grant select, insert, update, delete on invitations to app_user;

alter table invitations enable row level security;
drop policy if exists org_isolation on invitations;
create policy org_isolation on invitations
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);

-- Accept a pending invite: add the membership (idempotent) and mark it accepted.
-- SECURITY DEFINER because the accepting user is not yet in org_id, so the
-- org_isolation policy would block the org_members insert. Returns the joined org
-- (id, name, role) so the API can switch the client to it; returns no rows for an
-- unknown / revoked / already-accepted token.
create or replace function public.accept_invite(p_token text, p_user_id uuid)
returns table (org_id uuid, name text, role text)
language plpgsql
security definer
set search_path = public
as $$
-- The OUT columns (org_id/name/role) share names with org_members columns; this
-- resolves an otherwise-ambiguous reference in the INSERT to the column.
#variable_conflict use_column
declare
    inv invitations%rowtype;
begin
    select * into inv from invitations
        where token = p_token and status = 'pending'
        for update;
    if not found then
        return;
    end if;

    insert into org_members (user_id, org_id, role)
        values (p_user_id, inv.org_id, inv.role)
        on conflict (user_id, org_id) do nothing;

    update invitations set status = 'accepted', accepted_at = now()
        where id = inv.id;

    -- Return the *actual* membership role (an existing member keeps theirs).
    return query
        select o.id, o.name, m.role
        from orgs o
        join org_members m on m.org_id = o.id and m.user_id = p_user_id
        where o.id = inv.org_id;
end;
$$;

grant execute on function public.accept_invite(text, uuid) to app_user;
