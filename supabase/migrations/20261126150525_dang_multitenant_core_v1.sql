-- DANG BASELINE RECONSTRUCTION
-- Version: 20261126150525_dang_multitenant_core_v1
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create table public.organizations (
    id uuid primary key default gen_random_uuid(),
    name text not null
        check (length(btrim(name)) between 2 and 120),
    slug text not null unique
        check (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    status text not null default 'active'
        check (status in ('active', 'suspended')),
    default_locale text not null default 'fa'
        check (default_locale in ('fa', 'en', 'ar')),
    timezone text not null default 'Asia/Tehran',
    settings jsonb not null default '{}'::jsonb,
    created_by uuid not null
        references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.departments (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    name text not null
        check (length(btrim(name)) between 1 and 100),
    slug text not null
        check (slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    description text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint departments_organization_id_id_key
        unique (organization_id, id),
    constraint departments_organization_id_slug_key
        unique (organization_id, slug)
);

create table public.organization_members (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    user_id uuid not null
        references auth.users(id) on delete cascade,
    role text not null default 'viewer'
        check (role in ('owner', 'admin', 'manager', 'operator', 'viewer')),
    status text not null default 'active'
        check (status in ('active', 'suspended')),
    joined_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    department_id uuid,
    constraint organization_members_organization_id_user_id_key
        unique (organization_id, user_id)
);

create table public.agents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    name text not null
        check (length(btrim(name)) between 2 and 120),
    slug text not null
        check (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    description text,
    instructions text not null default '',
    model_provider text not null default 'managed'
        check (model_provider in (
            'managed', 'openai-compatible', 'ollama', 'gemini', 'custom'
        )),
    model_name text not null default 'default',
    config jsonb not null default '{}'::jsonb,
    is_enabled boolean not null default false,
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint agents_organization_id_id_key unique (organization_id, id),
    constraint agents_organization_id_slug_key unique (organization_id, slug)
);

create table public.workflow_registry (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    workflow_key text not null
        check (workflow_key ~ '^[a-z0-9][a-z0-9._-]{1,100}$'),
    display_name text not null,
    n8n_workflow_id text,
    description text,
    is_enabled boolean not null default false,
    risk_level text not null default 'low'
        check (risk_level in ('low', 'medium', 'high', 'critical')),
    required_roles text[] not null default array['owner', 'admin']::text[],
    config jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    credential_ref text,
    constraint workflow_registry_organization_id_workflow_key_key
        unique (organization_id, workflow_key)
);

create table public.tool_registry (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    tool_key text not null
        check (tool_key ~ '^[a-z0-9][a-z0-9._-]{1,100}$'),
    display_name text not null,
    description text,
    is_enabled boolean not null default false,
    risk_level text not null default 'low'
        check (risk_level in ('low', 'medium', 'high', 'critical')),
    required_roles text[] not null default array['owner', 'admin']::text[],
    config jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    secret_ref text,
    constraint tool_registry_organization_id_tool_key_key
        unique (organization_id, tool_key)
);

create table public.agent_runs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    agent_id uuid,
    user_id uuid references auth.users(id) on delete set null,
    request_id text not null,
    status text not null default 'queued'
        check (status in (
            'queued', 'running', 'succeeded', 'blocked', 'failed', 'cancelled'
        )),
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
    constraint agent_runs_organization_id_request_id_key
        unique (organization_id, request_id)
);

create table public.audit_events (
    id bigint generated always as identity primary key,
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    actor_user_id uuid references auth.users(id) on delete set null,
    event_type text not null,
    target_type text,
    target_id text,
    outcome text not null default 'success'
        check (outcome in ('success', 'denied', 'failure')),
    trace_id text,
    details jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table public.knowledge_documents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    agent_id uuid,
    title text not null
        check (length(btrim(title)) between 1 and 300),
    source_type text not null default 'text'
        check (source_type in ('text', 'file', 'url', 'integration')),
    source_uri text,
    content_hash text,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'ready', 'failed', 'archived')),
    metadata jsonb not null default '{}'::jsonb,
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint knowledge_documents_org_id_unique
        unique (organization_id, id)
);

create table public.knowledge_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    document_id uuid not null,
    chunk_index integer not null check (chunk_index >= 0),
    content text not null,
    embedding extensions.vector(1024),
    token_count integer check (token_count is null or token_count >= 0),
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    constraint knowledge_chunks_document_id_chunk_index_key
        unique (document_id, chunk_index)
);

alter table public.conversations
    add column organization_id uuid,
    add column agent_id uuid;

create or replace function public.set_org_updated_at()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $function$
begin
    new.updated_at := pg_catalog.now();
    return new;
end;
$function$;

revoke all on function public.set_org_updated_at()
    from public, anon, authenticated;
grant execute on function public.set_org_updated_at() to service_role;

create trigger organizations_set_updated_at
before update on public.organizations
for each row execute function public.set_org_updated_at();

create trigger departments_set_updated_at
before update on public.departments
for each row execute function public.set_org_updated_at();

create trigger agents_set_updated_at
before update on public.agents
for each row execute function public.set_org_updated_at();

create trigger workflow_registry_set_updated_at
before update on public.workflow_registry
for each row execute function public.set_org_updated_at();

create trigger tool_registry_set_updated_at
before update on public.tool_registry
for each row execute function public.set_org_updated_at();

create trigger knowledge_documents_set_updated_at
before update on public.knowledge_documents
for each row execute function public.set_org_updated_at();

alter table public.organizations enable row level security;
alter table public.organization_members enable row level security;
alter table public.departments enable row level security;
alter table public.agents enable row level security;
alter table public.workflow_registry enable row level security;
alter table public.tool_registry enable row level security;
alter table public.agent_runs enable row level security;
alter table public.audit_events enable row level security;
alter table public.knowledge_documents enable row level security;
alter table public.knowledge_chunks enable row level security;

comment on table public.organizations is 'DANG tenant organizations';
comment on table public.organization_members is 'DANG organization membership and RBAC roles';
comment on table public.agents is 'Organization-scoped configurable text AI agents';
comment on table public.knowledge_documents is 'Organization knowledge source metadata for RAG ingestion';
comment on table public.knowledge_chunks is 'Tenant-scoped knowledge chunks with pgvector embeddings';
comment on table public.audit_events is 'Append-only audit event store; writes reserved for trusted server components';

commit;
