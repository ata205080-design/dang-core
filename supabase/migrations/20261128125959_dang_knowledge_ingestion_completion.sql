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
        and default_locale ~ '^(auto|und|[A-Za-z0-9]{1,8}(-[A-Za-z0-9]{1,8})*)$'
    );

-- Keep tenant-configurable model selection within Google's active provider family.
alter table public.agents
    drop constraint if exists agents_model_provider_check;
alter table public.agents
    add constraint agents_model_provider_check
    check (model_provider in ('managed', 'gemini'));


create table if not exists public.knowledge_ingestion_jobs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'completed', 'failed')),
    attempts integer not null default 0 check (attempts >= 0),
    max_attempts integer not null default 5 check (max_attempts between 1 and 10),
    available_at timestamptz not null default clock_timestamp(),
    lease_token uuid,
    lease_expires_at timestamptz,
    claimed_by text,
    last_error_code text,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade,
    check (
        (status = 'processing' and lease_token is not null and lease_expires_at is not null)
        or
        (status <> 'processing' and lease_token is null and lease_expires_at is null)
    )
);

-- The original queue migration used a global document_id unique constraint.
-- The active-only partial index below is the intended retry/re-enqueue contract.
alter table public.knowledge_ingestion_jobs
    drop constraint if exists knowledge_ingestion_jobs_document_id_key;

create unique index if not exists knowledge_documents_org_content_hash_unique
    on public.knowledge_documents(organization_id, content_hash)
    where content_hash is not null;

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
as $$
    select auth.uid() is not null
       and private.is_org_member(p_organization_id)
       and exists (
           select 1
             from public.knowledge_ingestion_jobs q
            where q.organization_id = p_organization_id
              and q.document_id = p_document_id
              and q.status in ('queued','processing')
       );
$$;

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
)
returns table (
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
security definer
set search_path = ''
as $function$
begin
    if p_worker_id is null
       or char_length(btrim(p_worker_id)) not between 1 and 128
       or p_limit is null
       or p_limit not between 1 and 50
       or p_lease_seconds is null
       or p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Knowledge worker claim parameters are invalid';
    end if;

    update public.knowledge_ingestion_jobs job
       set status = 'completed',
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           updated_at = pg_catalog.clock_timestamp()
      from public.knowledge_documents document
     where document.id = job.document_id
       and document.organization_id = job.organization_id
       and job.status = 'processing'
       and job.lease_expires_at <= pg_catalog.clock_timestamp()
       and document.status = 'ready';

    update public.knowledge_ingestion_jobs job
       set status = 'failed',
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           last_error_code = 'lease_expired',
           updated_at = pg_catalog.clock_timestamp()
      from public.knowledge_documents document
     where document.id = job.document_id
       and document.organization_id = job.organization_id
       and job.status = 'processing'
       and job.lease_expires_at <= pg_catalog.clock_timestamp()
       and job.attempts >= job.max_attempts
       and document.status <> 'ready';

    update public.knowledge_documents document
       set status = 'failed',
           updated_at = pg_catalog.clock_timestamp()
      from public.knowledge_ingestion_jobs job
     where job.document_id = document.id
       and job.organization_id = document.organization_id
       and job.status = 'failed'
       and job.last_error_code = 'lease_expired'
       and document.status = 'processing';

    update public.knowledge_ingestion_jobs job
       set status = 'failed',
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           last_error_code = 'document_archived',
           updated_at = pg_catalog.clock_timestamp()
      from public.knowledge_documents document
     where document.id = job.document_id
       and document.organization_id = job.organization_id
       and document.status = 'archived'
       and job.status in ('queued', 'processing');

    return query
    with candidates as (
        select job.id
          from public.knowledge_ingestion_jobs job
          join public.knowledge_documents document
            on document.id = job.document_id
           and document.organization_id = job.organization_id
         where document.status <> 'archived'
           and (
                (job.status = 'queued' and job.available_at <= pg_catalog.clock_timestamp())
                or
                (
                    job.status = 'processing'
                    and job.lease_expires_at <= pg_catalog.clock_timestamp()
                    and job.attempts < job.max_attempts
                    and document.status <> 'ready'
                )
           )
         order by job.available_at, job.created_at
         for update of job skip locked
         limit p_limit
    ),
    claimed as (
        update public.knowledge_ingestion_jobs job
           set status = 'processing',
               attempts = job.attempts + 1,
               lease_token = pg_catalog.gen_random_uuid(),
               lease_expires_at = pg_catalog.clock_timestamp()
                    + pg_catalog.make_interval(secs => p_lease_seconds),
               claimed_by = p_worker_id,
               updated_at = pg_catalog.clock_timestamp()
          from candidates
         where job.id = candidates.id
        returning
            job.id,
            job.organization_id,
            job.document_id,
            job.lease_token,
            job.attempts
    ),
    documents_processing as (
        update public.knowledge_documents document
           set status = 'processing',
               updated_at = pg_catalog.clock_timestamp()
          from claimed
         where document.id = claimed.document_id
           and document.organization_id = claimed.organization_id
        returning document.id
    )
    select
        claimed.id,
        claimed.organization_id,
        claimed.document_id,
        document.source_uri,
        document.title,
        document.metadata,
        claimed.lease_token,
        claimed.attempts
      from claimed
      join public.knowledge_documents document
        on document.id = claimed.document_id
       and document.organization_id = claimed.organization_id;
end;
$function$;

create or replace function public.heartbeat_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_lease_seconds integer default 600
)
returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, auth
as $function$
declare
    v_updated integer;
begin
    if auth.role() <> 'service_role' then
        raise insufficient_privilege using message = 'Knowledge worker role is required';
    end if;

    if p_job_id is null
       or p_lease_token is null
       or p_lease_seconds is null
       or p_lease_seconds not between 30 and 1800 then
        raise invalid_parameter_value using message = 'Knowledge lease heartbeat parameters are invalid';
    end if;

    update public.knowledge_ingestion_jobs job
       set lease_expires_at = pg_catalog.clock_timestamp()
            + pg_catalog.make_interval(secs => p_lease_seconds),
           updated_at = pg_catalog.clock_timestamp()
     where job.id = p_job_id
       and job.status = 'processing'
       and job.lease_token = p_lease_token
       and job.lease_expires_at > pg_catalog.clock_timestamp();

    get diagnostics v_updated = row_count;
    return v_updated = 1;
end;
$function$;

create or replace function public.fail_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retryable boolean
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_document_id uuid;
    v_organization_id uuid;
    v_new_status text;
    v_updated integer;
    v_error_code text;
begin
    v_error_code := case
        when p_error_code ~ '^[a-z][a-z0-9_]{0,63}$' then p_error_code
        else 'ingestion_error'
    end;

    update public.knowledge_ingestion_jobs job
       set status = case
                when coalesce(p_retryable, false) and job.attempts < job.max_attempts
                    then 'queued'
                else 'failed'
           end,
           available_at = case
                when coalesce(p_retryable, false) and job.attempts < job.max_attempts
                    then pg_catalog.clock_timestamp()
                         + pg_catalog.make_interval(
                             secs => least(
                                 900::numeric,
                                 15 * pg_catalog.power(2::numeric, greatest(job.attempts - 1, 0))
                             )::double precision
                         )
                else job.available_at
           end,
           last_error_code = v_error_code,
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           updated_at = pg_catalog.clock_timestamp()
     where job.id = p_job_id
       and job.status = 'processing'
       and job.lease_token = p_lease_token
       and job.lease_expires_at > pg_catalog.clock_timestamp()
    returning job.document_id, job.organization_id, job.status
         into v_document_id, v_organization_id, v_new_status;

    get diagnostics v_updated = row_count;
    if v_updated <> 1 then
        return false;
    end if;

    update public.knowledge_documents document
       set status = case when v_new_status = 'queued' then 'pending' else 'failed' end,
           updated_at = pg_catalog.clock_timestamp()
     where document.id = v_document_id
       and document.organization_id = v_organization_id
       and document.status = 'processing';

    return true;
end;
$function$;

create or replace function public.replace_knowledge_document_chunks_from_worker(
    p_job_id uuid,
    p_lease_token uuid,
    p_chunks jsonb
)
returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, extensions, auth
as $function$
declare
    v_organization_id uuid;
    v_document_id uuid;
    v_document_status text;
    v_expected_dimensions integer;
    v_chunk jsonb;
    v_ordinal integer;
    v_content text;
    v_token_count integer;
    v_embedding extensions.vector;
    v_metadata jsonb;
    v_seen_ordinals integer[] := array[]::integer[];
    v_updated integer;
begin
    if auth.role() <> 'service_role' then
        raise insufficient_privilege using message = 'Knowledge worker role is required';
    end if;

    if p_job_id is null or p_lease_token is null then
        raise invalid_parameter_value using message = 'Knowledge worker lease is required';
    end if;

    select job.organization_id, job.document_id
      into v_organization_id, v_document_id
      from public.knowledge_ingestion_jobs job
     where job.id = p_job_id
       and job.status = 'processing'
       and job.lease_token = p_lease_token
       and job.lease_expires_at > pg_catalog.clock_timestamp()
     for update;

    if v_document_id is null then
        return false;
    end if;

    select document.status
      into v_document_status
      from public.knowledge_documents document
     where document.id = v_document_id
       and document.organization_id = v_organization_id
     for update;

    if v_document_status is distinct from 'processing' then
        return false;
    end if;

    if p_chunks is null
       or jsonb_typeof(p_chunks) is distinct from 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Knowledge chunk array is invalid';
    end if;

    select attribute.atttypmod
      into v_expected_dimensions
      from pg_catalog.pg_attribute attribute
     where attribute.attrelid = 'public.knowledge_chunks'::regclass
       and attribute.attname = 'embedding'
       and not attribute.attisdropped;

    for v_chunk in select value from jsonb_array_elements(p_chunks)
    loop
        if jsonb_typeof(v_chunk) is distinct from 'object'
           or jsonb_typeof(v_chunk->'embedding') is distinct from 'array'
           or jsonb_typeof(v_chunk->'content') is distinct from 'string'
           or jsonb_typeof(v_chunk->'ordinal') is distinct from 'number' then
            raise invalid_parameter_value using message = 'Knowledge chunk payload is invalid';
        end if;

        v_ordinal := (v_chunk->>'ordinal')::integer;
        v_content := v_chunk->>'content';
        v_token_count := coalesce((v_chunk->>'token_count')::integer, 0);
        v_embedding := (v_chunk->'embedding')::text::extensions.vector;
        v_metadata := coalesce(v_chunk->'metadata', '{}'::jsonb);

        if v_ordinal is null
           or v_ordinal < 0
           or v_ordinal = any(v_seen_ordinals)
           or v_content is null
           or char_length(btrim(v_content)) = 0
           or v_token_count < 0
           or v_embedding is null
           or jsonb_typeof(v_metadata) is distinct from 'object'
           or (
                v_expected_dimensions > 0
                and extensions.vector_dims(v_embedding) <> v_expected_dimensions
           ) then
            raise invalid_parameter_value using message = 'Knowledge chunk fields are invalid';
        end if;

        v_seen_ordinals := array_append(v_seen_ordinals, v_ordinal);
    end loop;

    delete from public.knowledge_chunks chunk
     where chunk.organization_id = v_organization_id
       and chunk.document_id = v_document_id;

    for v_chunk in select value from jsonb_array_elements(p_chunks)
    loop
        insert into public.knowledge_chunks (
            organization_id,
            document_id,
            chunk_index,
            content,
            embedding,
            token_count,
            metadata
        )
        values (
            v_organization_id,
            v_document_id,
            (v_chunk->>'ordinal')::integer,
            v_chunk->>'content',
            (v_chunk->'embedding')::text::extensions.vector,
            coalesce((v_chunk->>'token_count')::integer, 0),
            coalesce(v_chunk->'metadata', '{}'::jsonb)
        );
    end loop;

    update public.knowledge_documents
       set status = 'ready',
           updated_at = pg_catalog.clock_timestamp()
     where id = v_document_id
       and organization_id = v_organization_id;

    update public.knowledge_ingestion_jobs
       set status = 'completed',
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           last_error_code = null,
           updated_at = pg_catalog.clock_timestamp()
     where id = p_job_id
       and lease_token = p_lease_token
       and status = 'processing';

    get diagnostics v_updated = row_count;
    return v_updated = 1;
end;
$function$;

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
