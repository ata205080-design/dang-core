-- Additive completion of the existing DANG knowledge ingestion/retrieval contracts.
-- Apply only after the seven tenant/RAG baseline migrations are present in the target database.
-- This migration is source-only until reviewed and explicitly applied.

-- Remove the original fixed three-locale restriction. The language is selected per request/document.
alter table public.organizations
    alter column default_locale set default 'auto';
alter table public.organizations
    drop constraint if exists organizations_default_locale_check;
alter table public.organizations
    add constraint organizations_default_locale_check
    check (
        length(default_locale) <= 63
        and default_locale ~ '^(auto|und|[A-Za-z0-9]{1,8}(-[A-Za-z0-9]{1,8})*)create table if not exists public.knowledge_ingestion_jobs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    document_id uuid not null,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'completed', 'failed')),
    attempts integer not null default 0 check (attempts >= 0),
    available_at timestamptz not null default now(),
    worker_id text,
    lease_token uuid,
    lease_expires_at timestamptz,
    last_error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint knowledge_ingestion_jobs_org_document_fk
        foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade
);

create unique index if not exists knowledge_documents_org_content_hash_unique
    on public.knowledge_documents(organization_id, content_hash)
    where content_hash is not null;

create unique index if not exists knowledge_chunks_org_document_index_unique
    on public.knowledge_chunks(organization_id, document_id, chunk_index);

create unique index if not exists knowledge_ingestion_jobs_one_active_per_document
    on public.knowledge_ingestion_jobs(document_id)
    where status in ('queued', 'processing');

create index if not exists knowledge_ingestion_jobs_claim_idx
    on public.knowledge_ingestion_jobs(status, available_at, created_at)
    where status = 'queued';

create index if not exists knowledge_ingestion_jobs_lease_idx
    on public.knowledge_ingestion_jobs(lease_expires_at)
    where status = 'processing';

alter table public.knowledge_ingestion_jobs enable row level security;
revoke all on public.knowledge_ingestion_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.knowledge_ingestion_jobs to service_role;

create or replace function private.has_active_knowledge_ingestion_job(
    p_organization_id uuid,
    p_document_id uuid
) returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public, private
as $
    select auth.uid() is not null
       and private.is_org_member(p_organization_id)
       and exists (
           select 1
             from public.knowledge_ingestion_jobs q
            where q.organization_id = p_organization_id
              and q.document_id = p_document_id
              and q.status in ('queued','processing')
       );
$;

revoke all on function private.has_active_knowledge_ingestion_job(uuid,uuid)
    from public, anon;
grant execute on function private.has_active_knowledge_ingestion_job(uuid,uuid)
    to authenticated, service_role;

create or replace function public.create_knowledge_document(
    p_organization_id uuid,
    p_document_id uuid,
    p_title text,
    p_source_uri text,
    p_content_hash text,
    p_metadata jsonb default '{}'::jsonb
) returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_user_id uuid := auth.uid();
    v_existing public.knowledge_documents%rowtype;
begin
    if v_user_id is null
       or not private.has_org_role(p_organization_id, array['owner','admin','manager','operator']::text[]) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if p_document_id is null or p_document_id = '00000000-0000-0000-0000-000000000000'::uuid
       or length(btrim(coalesce(p_title,''))) not between 1 and 300
       or p_content_hash is null or p_content_hash !~ '^[0-9a-f]{64}$'
       or p_source_uri is null or length(btrim(p_source_uri)) = 0
       or length(btrim(p_source_uri)) > 2048
       or p_metadata is null or jsonb_typeof(p_metadata) <> 'object' then
        raise invalid_parameter_value using message = 'Invalid knowledge document metadata';
    end if;

    insert into public.knowledge_documents(
        id, organization_id, title, source_type, source_uri, content_hash,
        status, metadata, created_by
    )
    values (
        p_document_id, p_organization_id, btrim(p_title), 'file', p_source_uri,
        p_content_hash, 'pending', p_metadata, v_user_id
    )
    on conflict (id) do nothing;

    select * into v_existing
    from public.knowledge_documents
    where id = p_document_id and organization_id = p_organization_id;

    if not found
       or v_existing.title <> btrim(p_title)
       or coalesce(v_existing.content_hash,'') <> coalesce(p_content_hash,'') then
        raise unique_violation using message = 'Knowledge document ID conflicts with existing data';
    end if;
    return p_document_id;
end;
$$;

create or replace function public.begin_knowledge_document_ingestion(
    p_document_id uuid
) returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_organization_id uuid;
begin
    update public.knowledge_documents d
       set status = 'processing', updated_at = now()
     where d.id = p_document_id
       and d.status in ('pending','failed')
       and not private.has_active_knowledge_ingestion_job(
           d.organization_id, d.id
       )
       and private.has_org_role(
           d.organization_id, array['owner','admin','manager','operator']::text[]
       )
    returning d.organization_id into v_organization_id;
    if v_organization_id is null then
        raise insufficient_privilege using message = 'Knowledge document unavailable';
    end if;
    return v_organization_id;
end;
$$;

create or replace function public.fail_knowledge_document_ingestion(
    p_document_id uuid
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_rows integer;
begin
    update public.knowledge_documents d
       set status = 'failed', updated_at = now()
     where d.id = p_document_id
       and d.status <> 'ready'
       and not private.has_active_knowledge_ingestion_job(
           d.organization_id, d.id
       )
       and private.has_org_role(
           d.organization_id, array['owner','admin','manager','operator']::text[]
       );
    get diagnostics v_rows = row_count;
    return v_rows = 1;
end;
$$;

create or replace function public.get_knowledge_document_status(
    p_organization_id uuid,
    p_document_id uuid
) returns table(
    document_id uuid,
    document_status text,
    job_status text,
    attempts integer,
    last_error_code text,
    updated_at timestamptz
)
language sql
stable
security definer
set search_path = pg_catalog, public, private
as $$
    select d.id, d.status, j.status, coalesce(j.attempts,0),
           j.last_error_code, d.updated_at
      from public.knowledge_documents d
      left join lateral (
          select q.status, q.attempts, q.last_error_code
            from public.knowledge_ingestion_jobs q
           where q.organization_id = d.organization_id
             and q.document_id = d.id
           order by q.created_at desc
           limit 1
      ) j on true
     where d.organization_id = p_organization_id
       and d.id = p_document_id
       and auth.uid() is not null
       and private.is_org_member(p_organization_id);
$$;

create or replace function public.replace_knowledge_document_chunks(
    p_organization_id uuid,
    p_document_id uuid,
    p_chunks jsonb
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private, extensions
as $$
declare
    v_count integer;
begin
    if not private.has_org_role(
        p_organization_id, array['owner','admin','manager','operator']::text[]
    ) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Invalid knowledge chunk batch';
    end if;
    if not exists (
        select 1 from public.knowledge_documents d
         where d.id = p_document_id and d.organization_id = p_organization_id
           and d.status in ('pending','processing','failed')
           and not private.has_active_knowledge_ingestion_job(
               d.organization_id, d.id
           )
    ) then
        raise no_data_found using message = 'Knowledge document unavailable';
    end if;

    delete from public.knowledge_chunks
     where organization_id = p_organization_id and document_id = p_document_id;

    insert into public.knowledge_chunks(
        organization_id, document_id, chunk_index, content, embedding, token_count, metadata
    )
    select p_organization_id, p_document_id,
           (item->>'ordinal')::integer,
           item->>'content',
           case when item ? 'embedding' and item->'embedding' <> 'null'::jsonb
                then (item->'embedding')::text::extensions.vector else null end,
           nullif(item->>'token_count','')::integer,
           case when jsonb_typeof(item->'metadata') = 'object'
                then item->'metadata' else '{}'::jsonb end
      from jsonb_array_elements(p_chunks) as item
     order by (item->>'ordinal')::integer;

    get diagnostics v_count = row_count;
    if v_count <> jsonb_array_length(p_chunks) then
        raise check_violation using message = 'Knowledge chunk batch was incomplete';
    end if;

    update public.knowledge_documents d
       set status = 'ready',
           metadata = d.metadata || coalesce(p_chunks->0->'metadata','{}'::jsonb),
           updated_at = now()
     where d.id = p_document_id and d.organization_id = p_organization_id;
    return true;
end;
$$;

create or replace function public.enqueue_knowledge_ingestion(
    p_organization_id uuid,
    p_document_id uuid
) returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public, private
as $$
declare
    v_job_id uuid;
begin
    if auth.uid() is null or not private.has_org_role(
        p_organization_id, array['owner','admin','manager','operator']::text[]
    ) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if not exists (
        select 1 from public.knowledge_documents d
         where d.id = p_document_id and d.organization_id = p_organization_id
           and d.status in ('pending','failed')
    ) then
        raise no_data_found using message = 'Knowledge document unavailable';
    end if;

    insert into public.knowledge_ingestion_jobs(organization_id, document_id)
    values (p_organization_id, p_document_id)
    on conflict (document_id) where status in ('queued','processing')
    do update set updated_at = now()
    returning id into v_job_id;
    return v_job_id;
end;
$$;

create or replace function public.claim_knowledge_ingestion_jobs(
    p_worker_id text,
    p_limit integer default 10,
    p_lease_seconds integer default 600
) returns table(
    job_id uuid,
    organization_id uuid,
    document_id uuid,
    source_uri text,
    title text,
    metadata jsonb,
    lease_token uuid,
    attempts integer
)
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
begin
    if p_worker_id is null or length(btrim(p_worker_id)) not between 1 and 128
       or p_limit not between 1 and 50
       or p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Invalid ingestion worker claim parameters';
    end if;

    -- Expired leases are reclaimable; exhausted leases become terminal failures.
    update public.knowledge_ingestion_jobs q
       set status = 'failed',
           last_error_code = 'lease_expired_max_attempts',
           worker_id = null, lease_token = null, lease_expires_at = null,
           updated_at = now()
     where q.status = 'processing'
       and q.lease_expires_at <= now()
       and q.attempts >= 5;

    update public.knowledge_documents d
       set status = 'failed', updated_at = now()
     where d.status = 'processing'
       and exists (
           select 1 from public.knowledge_ingestion_jobs q
            where q.document_id = d.id
              and q.organization_id = d.organization_id
              and q.status = 'failed'
              and q.last_error_code = 'lease_expired_max_attempts'
       );

    return query
    with candidates as (
        select q.id
          from public.knowledge_ingestion_jobs q
         where (
             (q.status = 'queued' and q.available_at <= now() and q.attempts < 5)
             or
             (q.status = 'processing' and q.lease_expires_at <= now() and q.attempts < 5)
         )
         order by coalesce(q.lease_expires_at, q.available_at), q.created_at
         limit p_limit
         for update skip locked
    ), claimed as (
        update public.knowledge_ingestion_jobs q
           set status = 'processing',
               attempts = q.attempts + 1,
               worker_id = p_worker_id,
               lease_token = gen_random_uuid(),
               lease_expires_at = now() + make_interval(secs => p_lease_seconds),
               updated_at = now()
          from candidates c
         where q.id = c.id
        returning q.id, q.organization_id, q.document_id, q.lease_token, q.attempts
    )
    select c.id, c.organization_id, c.document_id, d.source_uri, d.title,
           d.metadata, c.lease_token, c.attempts
      from claimed c
      join public.knowledge_documents d
        on d.id = c.document_id and d.organization_id = c.organization_id;

    update public.knowledge_documents d
       set status = 'processing', updated_at = now()
     where exists (
         select 1 from public.knowledge_ingestion_jobs q
          where q.document_id = d.id and q.status = 'processing'
            and q.worker_id = p_worker_id
     );
end;
$$;

create or replace function public.heartbeat_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_lease_seconds integer default 600
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_rows integer;
begin
    if p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Invalid lease duration';
    end if;
    update public.knowledge_ingestion_jobs
       set lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now();
    get diagnostics v_rows = row_count;
    return v_rows = 1;
end;
$$;

create or replace function public.fail_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retryable boolean
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_job public.knowledge_ingestion_jobs%rowtype;
begin
    select * into v_job
      from public.knowledge_ingestion_jobs
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now()
     for update;
    if not found then
        return false;
    end if;

    update public.knowledge_ingestion_jobs
       set status = case when p_retryable and attempts < 5 then 'queued' else 'failed' end,
           available_at = case when p_retryable and attempts < 5
               then now() + make_interval(secs => least(900, 15 * (2 ^ greatest(attempts - 1,0))::integer))
               else available_at end,
           last_error_code = left(coalesce(p_error_code,'ingestion_error'),64),
           worker_id = null, lease_token = null, lease_expires_at = null, updated_at = now()
     where id = p_job_id;

    update public.knowledge_documents
       set status = case when p_retryable and v_job.attempts < 5 then 'pending' else 'failed' end,
           updated_at = now()
     where id = v_job.document_id and organization_id = v_job.organization_id
       and status <> 'ready';
    return true;
end;
$$;

create or replace function public.replace_knowledge_document_chunks_from_worker(
    p_job_id uuid,
    p_lease_token uuid,
    p_chunks jsonb
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, extensions
as $$
declare
    v_job public.knowledge_ingestion_jobs%rowtype;
    v_count integer;
begin
    select * into v_job
      from public.knowledge_ingestion_jobs
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now()
     for update;
    if not found then
        return false;
    end if;
    if p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Invalid knowledge chunk batch';
    end if;

    delete from public.knowledge_chunks
     where organization_id = v_job.organization_id and document_id = v_job.document_id;

    insert into public.knowledge_chunks(
        organization_id, document_id, chunk_index, content, embedding, token_count, metadata
    )
    select v_job.organization_id, v_job.document_id,
           (item->>'ordinal')::integer, item->>'content',
           case when item ? 'embedding' and item->'embedding' <> 'null'::jsonb
                then (item->'embedding')::text::extensions.vector else null end,
           nullif(item->>'token_count','')::integer,
           case when jsonb_typeof(item->'metadata') = 'object'
                then item->'metadata' else '{}'::jsonb end
      from jsonb_array_elements(p_chunks) as item
     order by (item->>'ordinal')::integer;

    get diagnostics v_count = row_count;
    if v_count <> jsonb_array_length(p_chunks) then
        raise check_violation using message = 'Knowledge chunk batch was incomplete';
    end if;

    update public.knowledge_documents d
       set status = 'ready',
           metadata = d.metadata || coalesce(p_chunks->0->'metadata','{}'::jsonb),
           updated_at = now()
     where d.id = v_job.document_id and d.organization_id = v_job.organization_id;

    update public.knowledge_ingestion_jobs
       set status = 'completed', worker_id = null, lease_token = null,
           lease_expires_at = null, last_error_code = null, updated_at = now()
     where id = p_job_id and lease_token = p_lease_token;
    return true;
end;
$$;

create or replace function public.search_knowledge_chunks_v2(
    p_organization_id uuid,
    p_query_embedding extensions.vector,
    p_match_count integer default 8,
    p_document_id uuid default null
) returns table(
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
security invoker
set search_path = pg_catalog, public, private, extensions
as $$
    select kc.id, kc.document_id, kc.content, kc.metadata,
           (1 - (kc.embedding <=> p_query_embedding))::real
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and kc.embedding is not null
       and (p_document_id is null or kd.id = p_document_id)
       and private.is_org_member(p_organization_id)
     order by kc.embedding <=> p_query_embedding
     limit greatest(1, least(coalesce(p_match_count,8),50));
$$;

create or replace function public.search_knowledge_chunks_lexical(
    p_organization_id uuid,
    p_query text,
    p_match_count integer default 8,
    p_document_id uuid default null
) returns table(
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
security invoker
set search_path = pg_catalog, public, private
as $$
    with query_terms as (
        select plainto_tsquery('simple', left(coalesce(p_query,''),4000)) as q
    )
    select kc.id, kc.document_id, kc.content, kc.metadata,
           greatest(
               ts_rank_cd(to_tsvector('simple', kc.content), query_terms.q),
               case when position(lower(left(p_query,256)) in lower(kc.content)) > 0
                    then 0.01 else 0 end
           )::real as similarity
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
      cross join query_terms
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and (p_document_id is null or kd.id = p_document_id)
       and private.is_org_member(p_organization_id)
       and (
           to_tsvector('simple', kc.content) @@ query_terms.q
           or (length(btrim(coalesce(p_query,''))) >= 2
               and position(lower(left(p_query,256)) in lower(kc.content)) > 0)
       )
     order by similarity desc, kc.created_at desc
     limit greatest(1, least(coalesce(p_match_count,8),50));
$$;

revoke all on function public.create_knowledge_document(uuid,uuid,text,text,text,jsonb) from public, anon;
revoke all on function public.begin_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.fail_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.get_knowledge_document_status(uuid,uuid) from public, anon;
revoke all on function public.replace_knowledge_document_chunks(uuid,uuid,jsonb) from public, anon;
revoke all on function public.enqueue_knowledge_ingestion(uuid,uuid) from public, anon;
revoke all on function public.claim_knowledge_ingestion_jobs(text,integer,integer) from public, anon, authenticated;
revoke all on function public.heartbeat_knowledge_ingestion_job(uuid,uuid,integer) from public, anon, authenticated;
revoke all on function public.fail_knowledge_ingestion_job(uuid,uuid,text,boolean) from public, anon, authenticated;
revoke all on function public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb) from public, anon, authenticated;
revoke all on function public.search_knowledge_chunks_v2(uuid,extensions.vector,integer,uuid) from public, anon;
revoke all on function public.search_knowledge_chunks_lexical(uuid,text,integer,uuid) from public, anon;

grant execute on function public.create_knowledge_document(uuid,uuid,text,text,text,jsonb) to authenticated;
grant execute on function public.begin_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.fail_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.get_knowledge_document_status(uuid,uuid) to authenticated;
grant execute on function public.replace_knowledge_document_chunks(uuid,uuid,jsonb) to authenticated;
grant execute on function public.enqueue_knowledge_ingestion(uuid,uuid) to authenticated;
grant execute on function public.claim_knowledge_ingestion_jobs(text,integer,integer) to service_role;
grant execute on function public.heartbeat_knowledge_ingestion_job(uuid,uuid,integer) to service_role;
grant execute on function public.fail_knowledge_ingestion_job(uuid,uuid,text,boolean) to service_role;
grant execute on function public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb) to service_role;
grant execute on function public.search_knowledge_chunks_v2(uuid,extensions.vector,integer,uuid) to authenticated;
grant execute on function public.search_knowledge_chunks_lexical(uuid,text,integer,uuid) to authenticated;

    );

-- Keep tenant-configurable model selection within Google's active provider family.
alter table public.agents
    drop constraint if exists agents_model_provider_check;
alter table public.agents
    add constraint agents_model_provider_check
    check (model_provider in ('managed', 'gemini'));

create table if not exists public.knowledge_ingestion_jobs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    document_id uuid not null,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'completed', 'failed')),
    attempts integer not null default 0 check (attempts >= 0),
    available_at timestamptz not null default now(),
    worker_id text,
    lease_token uuid,
    lease_expires_at timestamptz,
    last_error_code text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint knowledge_ingestion_jobs_org_document_fk
        foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade
);

create unique index if not exists knowledge_documents_org_content_hash_unique
    on public.knowledge_documents(organization_id, content_hash)
    where content_hash is not null;

create unique index if not exists knowledge_chunks_org_document_index_unique
    on public.knowledge_chunks(organization_id, document_id, chunk_index);

create unique index if not exists knowledge_ingestion_jobs_one_active_per_document
    on public.knowledge_ingestion_jobs(document_id)
    where status in ('queued', 'processing');

create index if not exists knowledge_ingestion_jobs_claim_idx
    on public.knowledge_ingestion_jobs(status, available_at, created_at)
    where status = 'queued';

create index if not exists knowledge_ingestion_jobs_lease_idx
    on public.knowledge_ingestion_jobs(lease_expires_at)
    where status = 'processing';

alter table public.knowledge_ingestion_jobs enable row level security;
revoke all on public.knowledge_ingestion_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.knowledge_ingestion_jobs to service_role;

create or replace function public.create_knowledge_document(
    p_organization_id uuid,
    p_document_id uuid,
    p_title text,
    p_source_uri text,
    p_content_hash text,
    p_metadata jsonb default '{}'::jsonb
) returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_user_id uuid := auth.uid();
    v_existing public.knowledge_documents%rowtype;
begin
    if v_user_id is null
       or not private.has_org_role(p_organization_id, array['owner','admin','manager','operator']::text[]) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if p_document_id is null or p_document_id = '00000000-0000-0000-0000-000000000000'::uuid
       or length(btrim(coalesce(p_title,''))) not between 1 and 300
       or p_content_hash is null or p_content_hash !~ '^[0-9a-f]{64}$'
       or p_source_uri is null or length(btrim(p_source_uri)) = 0
       or length(btrim(p_source_uri)) > 2048
       or p_metadata is null or jsonb_typeof(p_metadata) <> 'object' then
        raise invalid_parameter_value using message = 'Invalid knowledge document metadata';
    end if;

    insert into public.knowledge_documents(
        id, organization_id, title, source_type, source_uri, content_hash,
        status, metadata, created_by
    )
    values (
        p_document_id, p_organization_id, btrim(p_title), 'file', p_source_uri,
        p_content_hash, 'pending', p_metadata, v_user_id
    )
    on conflict (id) do nothing;

    select * into v_existing
    from public.knowledge_documents
    where id = p_document_id and organization_id = p_organization_id;

    if not found
       or v_existing.title <> btrim(p_title)
       or coalesce(v_existing.content_hash,'') <> coalesce(p_content_hash,'') then
        raise unique_violation using message = 'Knowledge document ID conflicts with existing data';
    end if;
    return p_document_id;
end;
$$;

create or replace function public.begin_knowledge_document_ingestion(
    p_document_id uuid
) returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_organization_id uuid;
begin
    update public.knowledge_documents d
       set status = 'processing', updated_at = now()
     where d.id = p_document_id
       and d.status in ('pending','failed','processing')
       and private.has_org_role(
           d.organization_id, array['owner','admin','manager','operator']::text[]
       )
    returning d.organization_id into v_organization_id;
    if v_organization_id is null then
        raise insufficient_privilege using message = 'Knowledge document unavailable';
    end if;
    return v_organization_id;
end;
$$;

create or replace function public.fail_knowledge_document_ingestion(
    p_document_id uuid
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $$
declare
    v_rows integer;
begin
    update public.knowledge_documents d
       set status = 'failed', updated_at = now()
     where d.id = p_document_id
       and d.status <> 'ready'
       and private.has_org_role(
           d.organization_id, array['owner','admin','manager','operator']::text[]
       );
    get diagnostics v_rows = row_count;
    return v_rows = 1;
end;
$$;

create or replace function public.get_knowledge_document_status(
    p_organization_id uuid,
    p_document_id uuid
) returns table(
    document_id uuid,
    document_status text,
    job_status text,
    attempts integer,
    last_error_code text,
    updated_at timestamptz
)
language sql
stable
security definer
set search_path = pg_catalog, public, private
as $$
    select d.id, d.status, j.status, coalesce(j.attempts,0),
           j.last_error_code, d.updated_at
      from public.knowledge_documents d
      left join lateral (
          select q.status, q.attempts, q.last_error_code
            from public.knowledge_ingestion_jobs q
           where q.organization_id = d.organization_id
             and q.document_id = d.id
           order by q.created_at desc
           limit 1
      ) j on true
     where d.organization_id = p_organization_id
       and d.id = p_document_id
       and auth.uid() is not null
       and private.is_org_member(p_organization_id);
$$;

create or replace function public.replace_knowledge_document_chunks(
    p_organization_id uuid,
    p_document_id uuid,
    p_chunks jsonb
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private, extensions
as $$
declare
    v_count integer;
begin
    if not private.has_org_role(
        p_organization_id, array['owner','admin','manager','operator']::text[]
    ) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Invalid knowledge chunk batch';
    end if;
    if not exists (
        select 1 from public.knowledge_documents d
         where d.id = p_document_id and d.organization_id = p_organization_id
           and d.status in ('pending','processing','failed')
    ) then
        raise no_data_found using message = 'Knowledge document unavailable';
    end if;

    delete from public.knowledge_chunks
     where organization_id = p_organization_id and document_id = p_document_id;

    insert into public.knowledge_chunks(
        organization_id, document_id, chunk_index, content, embedding, token_count, metadata
    )
    select p_organization_id, p_document_id,
           (item->>'ordinal')::integer,
           item->>'content',
           case when item ? 'embedding' and item->'embedding' <> 'null'::jsonb
                then (item->'embedding')::text::extensions.vector else null end,
           nullif(item->>'token_count','')::integer,
           case when jsonb_typeof(item->'metadata') = 'object'
                then item->'metadata' else '{}'::jsonb end
      from jsonb_array_elements(p_chunks) as item
     order by (item->>'ordinal')::integer;

    get diagnostics v_count = row_count;
    if v_count <> jsonb_array_length(p_chunks) then
        raise check_violation using message = 'Knowledge chunk batch was incomplete';
    end if;

    update public.knowledge_documents d
       set status = 'ready',
           metadata = d.metadata || coalesce(p_chunks->0->'metadata','{}'::jsonb),
           updated_at = now()
     where d.id = p_document_id and d.organization_id = p_organization_id;
    return true;
end;
$$;

create or replace function public.enqueue_knowledge_ingestion(
    p_organization_id uuid,
    p_document_id uuid
) returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public, private
as $$
declare
    v_job_id uuid;
begin
    if auth.uid() is null or not private.has_org_role(
        p_organization_id, array['owner','admin','manager','operator']::text[]
    ) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;
    if not exists (
        select 1 from public.knowledge_documents d
         where d.id = p_document_id and d.organization_id = p_organization_id
           and d.status in ('pending','failed')
    ) then
        raise no_data_found using message = 'Knowledge document unavailable';
    end if;

    insert into public.knowledge_ingestion_jobs(organization_id, document_id)
    values (p_organization_id, p_document_id)
    on conflict (document_id) where status in ('queued','processing')
    do update set updated_at = now()
    returning id into v_job_id;
    return v_job_id;
end;
$$;

create or replace function public.claim_knowledge_ingestion_jobs(
    p_worker_id text,
    p_limit integer default 10,
    p_lease_seconds integer default 600
) returns table(
    job_id uuid,
    organization_id uuid,
    document_id uuid,
    source_uri text,
    title text,
    metadata jsonb,
    lease_token uuid,
    attempts integer
)
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
begin
    if p_worker_id is null or length(btrim(p_worker_id)) not between 1 and 128
       or p_limit not between 1 and 50
       or p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Invalid ingestion worker claim parameters';
    end if;

    -- Expired leases are reclaimable; exhausted leases become terminal failures.
    update public.knowledge_ingestion_jobs q
       set status = 'failed',
           last_error_code = 'lease_expired_max_attempts',
           worker_id = null, lease_token = null, lease_expires_at = null,
           updated_at = now()
     where q.status = 'processing'
       and q.lease_expires_at <= now()
       and q.attempts >= 5;

    update public.knowledge_documents d
       set status = 'failed', updated_at = now()
     where d.status = 'processing'
       and exists (
           select 1 from public.knowledge_ingestion_jobs q
            where q.document_id = d.id
              and q.organization_id = d.organization_id
              and q.status = 'failed'
              and q.last_error_code = 'lease_expired_max_attempts'
       );

    return query
    with candidates as (
        select q.id
          from public.knowledge_ingestion_jobs q
         where (
             (q.status = 'queued' and q.available_at <= now() and q.attempts < 5)
             or
             (q.status = 'processing' and q.lease_expires_at <= now() and q.attempts < 5)
         )
         order by coalesce(q.lease_expires_at, q.available_at), q.created_at
         limit p_limit
         for update skip locked
    ), claimed as (
        update public.knowledge_ingestion_jobs q
           set status = 'processing',
               attempts = q.attempts + 1,
               worker_id = p_worker_id,
               lease_token = gen_random_uuid(),
               lease_expires_at = now() + make_interval(secs => p_lease_seconds),
               updated_at = now()
          from candidates c
         where q.id = c.id
        returning q.id, q.organization_id, q.document_id, q.lease_token, q.attempts
    )
    select c.id, c.organization_id, c.document_id, d.source_uri, d.title,
           d.metadata, c.lease_token, c.attempts
      from claimed c
      join public.knowledge_documents d
        on d.id = c.document_id and d.organization_id = c.organization_id;

    update public.knowledge_documents d
       set status = 'processing', updated_at = now()
     where exists (
         select 1 from public.knowledge_ingestion_jobs q
          where q.document_id = d.id and q.status = 'processing'
            and q.worker_id = p_worker_id
     );
end;
$$;

create or replace function public.heartbeat_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_lease_seconds integer default 600
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_rows integer;
begin
    if p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Invalid lease duration';
    end if;
    update public.knowledge_ingestion_jobs
       set lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now();
    get diagnostics v_rows = row_count;
    return v_rows = 1;
end;
$$;

create or replace function public.fail_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retryable boolean
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    v_job public.knowledge_ingestion_jobs%rowtype;
begin
    select * into v_job
      from public.knowledge_ingestion_jobs
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now()
     for update;
    if not found then
        return false;
    end if;

    update public.knowledge_ingestion_jobs
       set status = case when p_retryable and attempts < 5 then 'queued' else 'failed' end,
           available_at = case when p_retryable and attempts < 5
               then now() + make_interval(secs => least(900, 15 * (2 ^ greatest(attempts - 1,0))::integer))
               else available_at end,
           last_error_code = left(coalesce(p_error_code,'ingestion_error'),64),
           worker_id = null, lease_token = null, lease_expires_at = null, updated_at = now()
     where id = p_job_id;

    update public.knowledge_documents
       set status = case when p_retryable and v_job.attempts < 5 then 'pending' else 'failed' end,
           updated_at = now()
     where id = v_job.document_id and organization_id = v_job.organization_id
       and status <> 'ready';
    return true;
end;
$$;

create or replace function public.replace_knowledge_document_chunks_from_worker(
    p_job_id uuid,
    p_lease_token uuid,
    p_chunks jsonb
) returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, extensions
as $$
declare
    v_job public.knowledge_ingestion_jobs%rowtype;
    v_count integer;
begin
    select * into v_job
      from public.knowledge_ingestion_jobs
     where id = p_job_id and lease_token = p_lease_token
       and status = 'processing' and lease_expires_at > now()
     for update;
    if not found then
        return false;
    end if;
    if p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Invalid knowledge chunk batch';
    end if;

    delete from public.knowledge_chunks
     where organization_id = v_job.organization_id and document_id = v_job.document_id;

    insert into public.knowledge_chunks(
        organization_id, document_id, chunk_index, content, embedding, token_count, metadata
    )
    select v_job.organization_id, v_job.document_id,
           (item->>'ordinal')::integer, item->>'content',
           case when item ? 'embedding' and item->'embedding' <> 'null'::jsonb
                then (item->'embedding')::text::extensions.vector else null end,
           nullif(item->>'token_count','')::integer,
           case when jsonb_typeof(item->'metadata') = 'object'
                then item->'metadata' else '{}'::jsonb end
      from jsonb_array_elements(p_chunks) as item
     order by (item->>'ordinal')::integer;

    get diagnostics v_count = row_count;
    if v_count <> jsonb_array_length(p_chunks) then
        raise check_violation using message = 'Knowledge chunk batch was incomplete';
    end if;

    update public.knowledge_documents d
       set status = 'ready',
           metadata = d.metadata || coalesce(p_chunks->0->'metadata','{}'::jsonb),
           updated_at = now()
     where d.id = v_job.document_id and d.organization_id = v_job.organization_id;

    update public.knowledge_ingestion_jobs
       set status = 'completed', worker_id = null, lease_token = null,
           lease_expires_at = null, last_error_code = null, updated_at = now()
     where id = p_job_id and lease_token = p_lease_token;
    return true;
end;
$$;

create or replace function public.search_knowledge_chunks_v2(
    p_organization_id uuid,
    p_query_embedding extensions.vector,
    p_match_count integer default 8,
    p_document_id uuid default null
) returns table(
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
security invoker
set search_path = pg_catalog, public, private, extensions
as $$
    select kc.id, kc.document_id, kc.content, kc.metadata,
           (1 - (kc.embedding <=> p_query_embedding))::real
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and kc.embedding is not null
       and (p_document_id is null or kd.id = p_document_id)
       and private.is_org_member(p_organization_id)
     order by kc.embedding <=> p_query_embedding
     limit greatest(1, least(coalesce(p_match_count,8),50));
$$;

create or replace function public.search_knowledge_chunks_lexical(
    p_organization_id uuid,
    p_query text,
    p_match_count integer default 8,
    p_document_id uuid default null
) returns table(
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
security invoker
set search_path = pg_catalog, public, private
as $$
    with query_terms as (
        select plainto_tsquery('simple', left(coalesce(p_query,''),4000)) as q
    )
    select kc.id, kc.document_id, kc.content, kc.metadata,
           greatest(
               ts_rank_cd(to_tsvector('simple', kc.content), query_terms.q),
               case when position(lower(left(p_query,256)) in lower(kc.content)) > 0
                    then 0.01 else 0 end
           )::real as similarity
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
      cross join query_terms
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and (p_document_id is null or kd.id = p_document_id)
       and private.is_org_member(p_organization_id)
       and (
           to_tsvector('simple', kc.content) @@ query_terms.q
           or (length(btrim(coalesce(p_query,''))) >= 2
               and position(lower(left(p_query,256)) in lower(kc.content)) > 0)
       )
     order by similarity desc, kc.created_at desc
     limit greatest(1, least(coalesce(p_match_count,8),50));
$$;

revoke all on function public.create_knowledge_document(uuid,uuid,text,text,text,jsonb) from public, anon;
revoke all on function public.begin_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.fail_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.get_knowledge_document_status(uuid,uuid) from public, anon;
revoke all on function public.replace_knowledge_document_chunks(uuid,uuid,jsonb) from public, anon;
revoke all on function public.enqueue_knowledge_ingestion(uuid,uuid) from public, anon;
revoke all on function public.claim_knowledge_ingestion_jobs(text,integer,integer) from public, anon, authenticated;
revoke all on function public.heartbeat_knowledge_ingestion_job(uuid,uuid,integer) from public, anon, authenticated;
revoke all on function public.fail_knowledge_ingestion_job(uuid,uuid,text,boolean) from public, anon, authenticated;
revoke all on function public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb) from public, anon, authenticated;
revoke all on function public.search_knowledge_chunks_v2(uuid,extensions.vector,integer,uuid) from public, anon;
revoke all on function public.search_knowledge_chunks_lexical(uuid,text,integer,uuid) from public, anon;

grant execute on function public.create_knowledge_document(uuid,uuid,text,text,text,jsonb) to authenticated;
grant execute on function public.begin_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.fail_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.get_knowledge_document_status(uuid,uuid) to authenticated;
grant execute on function public.replace_knowledge_document_chunks(uuid,uuid,jsonb) to authenticated;
grant execute on function public.enqueue_knowledge_ingestion(uuid,uuid) to authenticated;
grant execute on function public.claim_knowledge_ingestion_jobs(text,integer,integer) to service_role;
grant execute on function public.heartbeat_knowledge_ingestion_job(uuid,uuid,integer) to service_role;
grant execute on function public.fail_knowledge_ingestion_job(uuid,uuid,text,boolean) to service_role;
grant execute on function public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb) to service_role;
grant execute on function public.search_knowledge_chunks_v2(uuid,extensions.vector,integer,uuid) to authenticated;
grant execute on function public.search_knowledge_chunks_lexical(uuid,text,integer,uuid) to authenticated;
