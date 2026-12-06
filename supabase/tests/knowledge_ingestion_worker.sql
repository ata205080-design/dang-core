begin;

insert into public.organizations (id)
values ('11111111-1111-4111-8111-111111111111');

insert into auth.users (id)
values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');

set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $enqueue$
declare
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_document_id constant uuid := '55555555-5555-4555-8555-555555555555';
    v_job_id uuid;
begin
    perform public.create_knowledge_document(
        v_organization_id,
        v_document_id,
        'Worker completion document',
        v_organization_id::text || '/' || v_document_id::text || '/worker.txt',
        repeat('d', 64),
        jsonb_build_object(
            'filename', 'worker.txt',
            'content_type', 'text/plain',
            'size_bytes', 128
        )
    );

    v_job_id := public.enqueue_knowledge_ingestion(v_organization_id, v_document_id);
    if v_job_id is null then
        raise exception 'Worker completion job was not enqueued';
    end if;
end;
$enqueue$;

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $worker$
declare
    v_job record;
    v_heartbeat boolean;
    v_completed boolean;
    v_status text;
    v_job_status text;
    v_chunk_count integer;
    v_bad_chunks jsonb := jsonb_build_array(
        jsonb_build_object(
            'ordinal', 0,
            'content', 'Duplicate ordinal one',
            'token_count', 3,
            'embedding', jsonb_build_array(0.1, 0.2, 0.3, 0.4)
        ),
        jsonb_build_object(
            'ordinal', 0,
            'content', 'Duplicate ordinal two',
            'token_count', 3,
            'embedding', jsonb_build_array(0.2, 0.3, 0.4, 0.5)
        )
    );
    v_chunks jsonb := jsonb_build_array(
        jsonb_build_object(
            'ordinal', 0,
            'content', 'The worker processed this private document.',
            'token_count', 8,
            'embedding', jsonb_build_array(0.1, 0.2, 0.3, 0.4)
        )
    );
begin
    select *
      into v_job
      from public.claim_knowledge_ingestion_jobs('worker-completion-test', 1, 600);

    if v_job.job_id is null or v_job.lease_token is null then
        raise exception 'Worker did not receive a valid lease';
    end if;

    v_heartbeat := public.heartbeat_knowledge_ingestion_job(
        v_job.job_id,
        v_job.lease_token,
        900
    );
    if not v_heartbeat then
        raise exception 'Active worker lease heartbeat was rejected';
    end if;

    begin
        perform public.replace_knowledge_document_chunks_from_worker(
            v_job.job_id,
            v_job.lease_token,
            v_bad_chunks
        );
        raise exception 'Worker accepted duplicate chunk ordinals';
    exception
        when invalid_parameter_value then
            null;
    end;

    select count(*)
      into v_chunk_count
      from public.knowledge_chunks chunk
     where chunk.document_id = v_job.document_id;
    if v_chunk_count <> 0 then
        raise exception 'Invalid worker chunk replacement changed persisted chunks';
    end if;

    v_completed := public.replace_knowledge_document_chunks_from_worker(
        v_job.job_id,
        v_job.lease_token,
        v_chunks
    );
    if not v_completed then
        raise exception 'Worker completion was rejected for an active lease';
    end if;

    select document.status
      into v_status
      from public.knowledge_documents document
     where document.id = v_job.document_id;

    select job.status
      into v_job_status
      from public.knowledge_ingestion_jobs job
     where job.id = v_job.job_id;

    select count(*)
      into v_chunk_count
      from public.knowledge_chunks chunk
     where chunk.document_id = v_job.document_id;

    if v_status <> 'ready'
       or v_job_status <> 'completed'
       or v_chunk_count <> 1 then
        raise exception 'Worker completion did not atomically publish chunks and finish the job';
    end if;

    if public.heartbeat_knowledge_ingestion_job(
        v_job.job_id,
        v_job.lease_token,
        600
    ) then
        raise exception 'A completed job accepted a stale lease heartbeat';
    end if;

    if public.replace_knowledge_document_chunks_from_worker(
        v_job.job_id,
        v_job.lease_token,
        v_chunks
    ) then
        raise exception 'A completed job accepted stale worker output';
    end if;
end;
$worker$;

rollback;
