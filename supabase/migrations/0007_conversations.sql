-- Document Intelligence — server-side saved conversations (Phase 2 follow-up)
--
-- Chat threads were client-only (localStorage in useConversations.ts): a refresh
-- on another device lost them. This migration persists conversations + their
-- messages per org, mirroring the tenancy + RLS pattern of 0001/0002 so the new
-- tables are isolated exactly like collections/documents/chunks.
--
-- Org-scoped (not user-scoped) is deliberate and consistent with the rest of the
-- schema: the signup trigger (0003) creates a *personal* org per user, so today
-- "org-scoped" == "user-private". If multi-member orgs ever share a workspace,
-- a user_id column + policy refinement would be the follow-up.

-- ---------- Conversations ----------
create table if not exists conversations (
    id            uuid primary key default gen_random_uuid(),  -- usually client-chosen
    org_id        uuid not null references orgs(id) on delete cascade,
    title         text not null default 'New chat',
    -- Per-conversation document scope, mirroring StoredConversation.documentIds.
    -- Tri-state preserved for the send-gate: NULL = legacy "all documents",
    -- '{}' = a new chat that must pick before sending, '{ids}' = scoped.
    document_ids  uuid[],
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);
create index if not exists idx_conversations_org on conversations(org_id);

-- ---------- Messages ----------
create table if not exists conversation_messages (
    id              uuid primary key default gen_random_uuid(),
    conversation_id uuid not null references conversations(id) on delete cascade,
    org_id          uuid not null references orgs(id) on delete cascade,
    role            text not null,  -- 'user' | 'assistant'
    content         text not null,
    -- Raw SSE citation payload (the same array the `citations` event carries).
    -- The client re-applies planCitations() at render, so persisting the raw
    -- citations reproduces the identical chips/highlights on reload. NULL for
    -- user turns / answers with no citations.
    citations       jsonb,
    ordinal         int not null,   -- stable per-conversation order
    created_at      timestamptz not null default now()
);
create index if not exists idx_conv_messages_conversation
    on conversation_messages(conversation_id);
create index if not exists idx_conv_messages_org on conversation_messages(org_id);

-- ---------- Grants (least privilege, matching 0002) ----------
grant select, insert, update, delete on conversations         to app_user;
grant select, insert, update, delete on conversation_messages to app_user;

-- ---------- RLS ----------
alter table conversations         enable row level security;
alter table conversation_messages enable row level security;

-- Same fail-closed org_isolation policy keyed on the transaction-local
-- app.org_id GUC (see 0002_rls.sql). DROP-before-CREATE keeps it re-runnable.
drop policy if exists org_isolation on conversations;
create policy org_isolation on conversations
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);

drop policy if exists org_isolation on conversation_messages;
create policy org_isolation on conversation_messages
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);
