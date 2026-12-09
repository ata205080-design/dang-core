create role authenticated nologin;
create role anon nologin;
create role service_role nologin bypassrls;

create schema extensions;
create extension if not exists vector with schema extensions;
create extension if not exists pgcrypto with schema extensions;
grant usage on schema extensions to authenticated, service_role;
grant usage on type extensions.vector to authenticated, service_role;
grant execute on all functions in schema extensions to authenticated, service_role;

create schema private;
create schema auth;
create table auth.users (id uuid primary key);

create table public.profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    display_name text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.user_settings (
    user_id uuid primary key references auth.users(id) on delete cascade,
    settings jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);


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

create or replace function private.has_org_role(p_org_id uuid, p_roles text[])
returns boolean
language sql
stable
as $function$
    select p_org_id is not null and cardinality(p_roles) > 0;
$function$;

grant usage on schema auth, private to authenticated, service_role;
grant execute on function auth.uid() to authenticated;
grant execute on function private.is_org_member(uuid) to authenticated;
grant execute on function private.has_org_role(uuid, text[]) to authenticated;

create table public.organizations (
    id uuid primary key,
    created_by uuid references auth.users(id) on delete restrict
);
create table public.agents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    name text not null,
    slug text not null,
    description text,
    instructions text not null,
    model_provider text not null,
    model_name text not null,
    config jsonb not null default '{}'::jsonb,
    is_enabled boolean not null default true,
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, slug)
);

-- workflow registry mirror
create table public.workflow_registry (id uuid primary key default gen_random_uuid(), organization_id uuid not null references public.organizations(id) on delete cascade, workflow_key text not null check (workflow_key ~ '^[a-z0-9][a-z0-9._-]{1,100}$'), display_name text not null, description text, is_enabled boolean not null default false, risk_level text not null default 'low' check (risk_level in ('low','medium','high','critical')), required_roles text[] not null default array['owner','admin']::text[], config jsonb not null default '{}'::jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now(), credential_ref text, unique (organization_id, workflow_key), unique (organization_id,id));
alter table public.workflow_registry enable row level security;
grant select, insert, update, delete on public.workflow_registry to authenticated;
create policy workflow_registry_select_member on public.workflow_registry for select to authenticated using (private.is_org_member(organization_id));
create policy workflow_registry_insert_manage on public.workflow_registry for insert to authenticated with check (private.has_org_role(organization_id, array['owner','admin']::text[]));
create policy workflow_registry_update_manage on public.workflow_registry for update to authenticated using (private.has_org_role(organization_id, array['owner','admin']::text[])) with check (private.has_org_role(organization_id, array['owner','admin']::text[]));
create policy workflow_registry_delete_manage on public.workflow_registry for delete to authenticated using (private.has_org_role(organization_id, array['owner','admin']::text[]));

create table public.agent_runs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    agent_id uuid references public.agents(id) on delete set null,
    user_id uuid references auth.users(id) on delete set null,
    request_id text not null,
    status text not null,
    request_summary text,
    result_summary text,
    model_provider text,
    model_name text,
    input_tokens integer,
    output_tokens integer,
    latency_ms integer,
    error_code text,
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    finished_at timestamptz,
    unique (organization_id, request_id)
);

create table public.audit_events (
    id bigint generated by default as identity primary key,
    organization_id uuid not null references public.organizations(id) on delete cascade,
    actor_user_id uuid references auth.users(id) on delete set null,
    event_type text not null,
    target_type text,
    target_id text,
    outcome text not null default 'success',
    trace_id text,
    details jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

-- Minimal membership shape used by the Google Play billing owner/admin guard
-- in disposable integration tests. Production schema is managed separately.
create table public.organization_members (
    organization_id uuid not null references public.organizations(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    role text not null,
    status text not null,
    primary key (organization_id, user_id)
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
    organization_id uuid not null references public.organizations(id) on delete cascade,
    agent_id uuid,
    title text not null check (char_length(btrim(title)) between 1 and 300),
    source_type text not null check (source_type in ('text', 'file', 'url', 'integration')),
    source_uri text,
    content_hash text,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'ready', 'failed', 'archived')),
    metadata jsonb not null default '{}'::jsonb,
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id)
);

create table public.knowledge_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    document_id uuid not null,
    chunk_index integer not null check (chunk_index >= 0),
    content text not null,
    embedding extensions.vector(4),
    token_count integer check (token_count is null or token_count >= 0),
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (document_id, chunk_index),
    foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade
);

create index knowledge_chunks_embedding_hnsw_idx
    on public.knowledge_chunks using hnsw (embedding extensions.vector_cosine_ops);

alter table public.knowledge_documents enable row level security;
alter table public.knowledge_chunks enable row level security;
grant select, insert, update, delete
    on public.knowledge_documents, public.knowledge_chunks to authenticated;

create policy knowledge_documents_select_scoped on public.knowledge_documents
for select to authenticated using (
    private.is_org_member(organization_id)
);
create policy knowledge_documents_insert_manage on public.knowledge_documents
for insert to authenticated with check (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);
create policy knowledge_documents_update_manage on public.knowledge_documents
for update to authenticated using (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
) with check (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);
create policy knowledge_documents_delete_manage on public.knowledge_documents
for delete to authenticated using (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);

create policy knowledge_chunks_select_scoped on public.knowledge_chunks
for select to authenticated using (
    private.is_org_member(organization_id)
);
create policy knowledge_chunks_insert_manage on public.knowledge_chunks
for insert to authenticated with check (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);
create policy knowledge_chunks_update_manage on public.knowledge_chunks
for update to authenticated using (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
) with check (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);
create policy knowledge_chunks_delete_manage on public.knowledge_chunks
for delete to authenticated using (
    private.has_org_role(organization_id, array['owner', 'admin', 'manager', 'operator'])
);

grant select, insert, update, delete
    on public.knowledge_documents, public.knowledge_chunks
    to service_role;


create or replace function auth.role()
returns text
language sql
stable
as $function$
    select nullif(current_setting('request.jwt.claim.role', true), '');
$function$;

grant execute on function auth.role() to authenticated, service_role;


create schema if not exists storage;

create table storage.buckets (
    id text primary key,
    name text not null,
    public boolean not null default false,
    file_size_limit bigint,
    allowed_mime_types text[]
);

create table storage.objects (
    id uuid primary key default gen_random_uuid(),
    bucket_id text not null references storage.buckets(id),
    name text not null,
    owner_id uuid,
    metadata jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (bucket_id, name)
);

create or replace function storage.foldername(name text)
returns text[]
language sql
immutable
as $function$
    select case
        when position('/' in name) > 0
        then (string_to_array(name, '/'))[1:array_length(string_to_array(name, '/'), 1) - 1]
        else null
    end;
$function$;

alter table storage.objects enable row level security;
grant usage on schema storage to authenticated, service_role;
grant select, insert, update, delete on storage.objects to authenticated, service_role;
grant select, insert, update, delete on storage.buckets to service_role;
