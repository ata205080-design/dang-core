create role authenticated nologin;
create role anon nologin;
create role service_role nologin bypassrls;

create schema private;
create schema auth;
create table auth.users (id uuid primary key);

create or replace function auth.uid()
returns uuid
language sql
stable
as $function$
    select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid;
$function$;

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
as $function$
    select p_org_id is not null;
$function$;

grant usage on schema auth, private to authenticated;
grant execute on function auth.uid() to authenticated;
grant execute on function private.is_org_member(uuid) to authenticated;

create table public.organizations (
    id uuid primary key
);

create table public.conversations (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    title text not null default 'New conversation',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    organization_id uuid references public.organizations(id),
    agent_id uuid
);

create table public.messages (
    id uuid primary key default gen_random_uuid(),
    conversation_id uuid not null references public.conversations(id) on delete cascade,
    user_id uuid not null,
    role text not null,
    content text not null,
    created_at timestamptz not null default now()
);

alter table public.conversations enable row level security;
alter table public.messages enable row level security;
grant select, insert, update, delete on public.conversations to authenticated;
grant select, insert, update, delete on public.messages to authenticated;

create policy conversations_select_scoped on public.conversations
for select to authenticated using (
    user_id = (select auth.uid())
    and ((organization_id is null) or private.is_org_member(organization_id))
);
create policy conversations_insert_scoped on public.conversations
for insert to authenticated with check (
    user_id = (select auth.uid())
    and ((organization_id is null) or private.is_org_member(organization_id))
);
create policy conversations_update_scoped on public.conversations
for update to authenticated using (
    user_id = (select auth.uid())
    and ((organization_id is null) or private.is_org_member(organization_id))
) with check (
    user_id = (select auth.uid())
    and ((organization_id is null) or private.is_org_member(organization_id))
);
create policy conversations_delete_scoped on public.conversations
for delete to authenticated using (
    user_id = (select auth.uid())
    and ((organization_id is null) or private.is_org_member(organization_id))
);

create policy messages_select_scoped on public.messages
for select to authenticated using (
    user_id = (select auth.uid())
    and exists (
        select 1 from public.conversations c
        where c.id = messages.conversation_id
          and c.user_id = (select auth.uid())
          and ((c.organization_id is null) or private.is_org_member(c.organization_id))
    )
);
create policy messages_insert_scoped on public.messages
for insert to authenticated with check (
    user_id = (select auth.uid())
    and exists (
        select 1 from public.conversations c
        where c.id = messages.conversation_id
          and c.user_id = (select auth.uid())
          and ((c.organization_id is null) or private.is_org_member(c.organization_id))
    )
);
create policy messages_update_scoped on public.messages
for update to authenticated using (
    user_id = (select auth.uid())
    and exists (
        select 1 from public.conversations c
        where c.id = messages.conversation_id
          and c.user_id = (select auth.uid())
          and ((c.organization_id is null) or private.is_org_member(c.organization_id))
    )
) with check (
    user_id = (select auth.uid())
    and exists (
        select 1 from public.conversations c
        where c.id = messages.conversation_id
          and c.user_id = (select auth.uid())
          and ((c.organization_id is null) or private.is_org_member(c.organization_id))
    )
);
create policy messages_delete_scoped on public.messages
for delete to authenticated using (
    user_id = (select auth.uid())
    and exists (
        select 1 from public.conversations c
        where c.id = messages.conversation_id
          and c.user_id = (select auth.uid())
          and ((c.organization_id is null) or private.is_org_member(c.organization_id))
    )
);

create table public.knowledge_documents (
    id uuid primary key,
    organization_id uuid not null,
    agent_id uuid,
    title text not null,
    source_type text not null,
    source_uri text,
    content_hash text,
    status text not null,
    metadata jsonb not null default '{}'::jsonb,
    created_by uuid,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id)
);

create table public.knowledge_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    chunk_index integer not null,
    content text not null,
    embedding vector(1024),
    token_count integer,
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

alter table public.knowledge_documents enable row level security;
alter table public.knowledge_chunks enable row level security;
grant select on public.knowledge_documents, public.knowledge_chunks to authenticated;

create policy knowledge_documents_select_scoped on public.knowledge_documents
for select to authenticated using (
    private.is_org_member(organization_id)
);
create policy knowledge_chunks_select_scoped on public.knowledge_chunks
for select to authenticated using (
    private.is_org_member(organization_id)
);
