-- Isolated PostgreSQL contract harness. Never run against the production Supabase project.
create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;

create schema auth;
create schema private;
create schema extensions;
create extension vector with schema extensions;

create table auth.users (id uuid primary key);

create function auth.role() returns text
language sql stable
as $$ select coalesce(nullif(current_setting('request.jwt.claim.role', true), ''), current_user) $$;

create function auth.uid() returns uuid
language sql stable
as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;

create function private.is_org_member(p_organization_id uuid) returns boolean
language sql stable security definer
set search_path = pg_catalog
as $$ select true $$;

create function private.has_org_role(
    p_organization_id uuid,
    p_roles text[]
) returns boolean
language sql stable security definer
set search_path = pg_catalog
as $$ select true $$;

create table public.organizations (
    id uuid primary key default gen_random_uuid(),
    default_locale text not null default 'fa',
    constraint organizations_default_locale_check
        check (default_locale = any (array['fa','en','ar']::text[]))
);

create table public.agents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    model_provider text not null default 'managed',
    constraint agents_model_provider_check
        check (model_provider = any (
            array['managed','openai-compatible','ollama','gemini','custom']::text[]
        )),
    unique (organization_id, id)
);

create table public.knowledge_documents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    agent_id uuid,
    title text not null,
    source_type text not null default 'text'
        check (source_type = any (array['text','file','url','integration']::text[])),
    source_uri text,
    content_hash text,
    status text not null default 'pending'
        check (status = any (array['pending','processing','ready','failed','archived']::text[])),
    metadata jsonb not null default '{}'::jsonb,
    created_by uuid,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id),
    constraint knowledge_documents_org_agent_fk
        foreign key (organization_id, agent_id)
        references public.agents(organization_id, id)
);

create table public.knowledge_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    document_id uuid not null,
    chunk_index integer not null check (chunk_index >= 0),
    content text not null,
    embedding extensions.vector(1024),
    token_count integer check (token_count is null or token_count >= 0),
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (document_id, chunk_index),
    constraint knowledge_chunks_org_document_fk
        foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade
);

grant usage on schema public, auth, private, extensions to anon, authenticated, service_role;
grant select, insert, update, delete, truncate on all tables in schema public
    to anon, authenticated;
grant execute on function auth.uid() to anon, authenticated, service_role;
grant execute on function private.is_org_member(uuid) to authenticated, service_role;
grant execute on function private.has_org_role(uuid,text[]) to authenticated, service_role;
