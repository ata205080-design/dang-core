create role authenticated nologin;
create role anon nologin;
create role service_role nologin bypassrls;

create schema private;

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
as $function$
    select p_org_id is not null;
$function$;

create table public.knowledge_documents (
    id uuid primary key,
    organization_id uuid not null,
    status text not null,
    unique (organization_id, id)
);

create table public.knowledge_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    content text not null,
    metadata jsonb not null default '{}'::jsonb
);
