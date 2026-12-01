begin;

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

revoke all on function public.heartbeat_knowledge_ingestion_job(uuid, uuid, integer)
    from public, anon, authenticated;
revoke all on function public.replace_knowledge_document_chunks_from_worker(uuid, uuid, jsonb)
    from public, anon, authenticated;

grant execute on function public.heartbeat_knowledge_ingestion_job(uuid, uuid, integer)
    to service_role;
grant execute on function public.replace_knowledge_document_chunks_from_worker(uuid, uuid, jsonb)
    to service_role;

commit;
