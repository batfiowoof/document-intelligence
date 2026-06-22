-- Document Intelligence — answer feedback (👍/👎) (Next-wave feature #2)
--
-- Lets a user rate each assistant answer. This is the first signal source that
-- can later feed the citation-accuracy eval (backend/eval/). Mirrors the
-- tenancy + RLS pattern of 0007_conversations.sql so the table is isolated
-- exactly like conversations/conversation_messages.
--
-- A vote targets an assistant turn by (conversation_id, message_ordinal) rather
-- than a FK to conversation_messages: that table has no unique constraint on
-- (conversation_id, ordinal) to reference, yet ordinal is unique per
-- conversation by construction (_NEXT_ORDINAL in queries.py). Org-scoped (not
-- user-scoped), consistent with the rest of the schema (personal org per user).

create table if not exists message_feedback (
    id               uuid primary key default gen_random_uuid(),
    org_id           uuid not null references orgs(id) on delete cascade,
    conversation_id  uuid not null references conversations(id) on delete cascade,
    message_ordinal  int not null,
    -- 1 = thumbs up, -1 = thumbs down. Un-voting deletes the row.
    rating           smallint not null check (rating in (-1, 1)),
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),
    -- One vote per answer; the upsert in queries.set_message_feedback keys on this.
    unique (conversation_id, message_ordinal)
);
create index if not exists idx_message_feedback_org on message_feedback(org_id);
create index if not exists idx_message_feedback_conversation
    on message_feedback(conversation_id);

-- ---------- Grants (least privilege, matching 0002) ----------
grant select, insert, update, delete on message_feedback to app_user;

-- ---------- RLS ----------
alter table message_feedback enable row level security;

-- Same fail-closed org_isolation policy keyed on the transaction-local
-- app.org_id GUC (see 0002_rls.sql). DROP-before-CREATE keeps it re-runnable.
drop policy if exists org_isolation on message_feedback;
create policy org_isolation on message_feedback
    for all
    using (org_id = current_setting('app.org_id', true)::uuid)
    with check (org_id = current_setting('app.org_id', true)::uuid);
