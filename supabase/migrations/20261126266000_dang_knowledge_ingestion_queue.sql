begin;

create table public.knowledge_ingestion_jobs (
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
    unique (document_id),
    foreign key (organization_id, document_id)
        references public.knowledge_documents(organization_id, id) on delete cascade,
    check (
        (status = 'processing' and lease_token is not null and lease_expires_at is not null)
        or
        (status <> 'processing' and lease_token is null and lease_expires_at is null)
    )
);

create index knowledge_ingestion_jobs_queued_idx
    on public.knowledge_ingestion_jobs(available_at, created_at)
    where status = 'queued';

create index knowledge_ingestion_jobs_lease_idx
    on public.knowledge_ingestion_jobs(lease_expires_at)
    where status = 'processing';

alter table public.knowledge_ingestion_jobs enable row level security;
revoke all on public.knowledge_ingestion_jobs from public, anon, authenticated;
grant select, insert, update, delete on public.knowledge_ingestion_jobs to service_role;

create or replace function public.enqueue_knowledge_ingestion(
    p_organization_id uuid,
    p_document_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_created_by uuid;
    v_document_status text;
    v_job_id uuid;
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_document_id is null
       or not private.has_org_role(
            p_organization_id,
            array['owner', 'admin', 'manager', 'operator']
       ) then
        raise insufficient_privilege using message = 'Knowledge ingestion enqueue is not permitted';
    end if;

    select document.created_by, document.status
      into v_created_by, v_document_status
      from public.knowledge_documents document
     where document.id = p_document_id
       and document.organization_id = p_organization_id;

    if not found
       or v_created_by is distinct from auth.uid()
       or v_document_status = 'archived' then
        raise insufficient_privilege using message = 'Knowledge document is unavailable';
    end if;

    insert into public.knowledge_ingestion_jobs (
        organization_id,
        document_id
    )
    values (
        p_organization_id,
        p_document_id
    )
    on conflict (document_id) do nothing
    returning id into v_job_id;

    if v_job_id is null then
        update public.knowledge_ingestion_jobs job
           set status = 'queued',
               attempts = 0,
               available_at = pg_catalog.clock_timestamp(),
               lease_token = null,
               lease_expires_at = null,
               claimed_by = null,
               last_error_code = null,
               updated_at = pg_catalog.clock_timestamp()
         where job.document_id = p_document_id
           and job.organization_id = p_organization_id
           and job.status in ('failed', 'completed')
        returning id into v_job_id;
    end if;

    if v_job_id is null then
        select job.id
          into v_job_id
          from public.knowledge_ingestion_jobs job
         where job.document_id = p_document_id
           and job.organization_id = p_organization_id;
    end if;

    return v_job_id;
end;
$function$;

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

create or replace function public.complete_knowledge_ingestion_job(
    p_job_id uuid,
    p_lease_token uuid
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_updated integer;
begin
    update public.knowledge_ingestion_jobs job
       set status = 'completed',
           lease_token = null,
           lease_expires_at = null,
           claimed_by = null,
           last_error_code = null,
           updated_at = pg_catalog.clock_timestamp()
     where job.id = p_job_id
       and job.status = 'processing'
       and job.lease_token = p_lease_token
       and job.lease_expires_at > pg_catalog.clock_timestamp()
       and exists (
            select 1
              from public.knowledge_documents document
             where document.id = job.document_id
               and document.organization_id = job.organization_id
               and document.status = 'ready'
       );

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

revoke all on function public.enqueue_knowledge_ingestion(uuid, uuid)
    from public, anon;
revoke all on function public.claim_knowledge_ingestion_jobs(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_knowledge_ingestion_job(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_knowledge_ingestion_job(uuid, uuid, text, boolean)
    from public, anon, authenticated;

grant execute on function public.enqueue_knowledge_ingestion(uuid, uuid)
    to authenticated;
grant execute on function public.claim_knowledge_ingestion_jobs(text, integer, integer)
    to service_role;
grant execute on function public.complete_knowledge_ingestion_job(uuid, uuid)
    to service_role;
grant execute on function public.fail_knowledge_ingestion_job(uuid, uuid, text, boolean)
    to service_role;

commit;
