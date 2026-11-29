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
    v_document_id constant uuid := '33333333-3333-4333-8333-333333333333';
    v_job_id uuid;
    v_retry_job_id uuid;
begin
    perform public.create_knowledge_document(
        v_organization_id,
        v_document_id,
        'Queue test document',
        v_organization_id::text || '/' || v_document_id::text || '/queue-test.txt',
        repeat('c', 64),
        jsonb_build_object('filename', 'queue-test.txt', 'content_type', 'text/plain')
    );

    v_job_id := public.enqueue_knowledge_ingestion(v_organization_id, v_document_id);
    v_retry_job_id := public.enqueue_knowledge_ingestion(v_organization_id, v_document_id);

    if v_job_id is null or v_job_id <> v_retry_job_id then
        raise exception 'Queue enqueue is not idempotent';
    end if;

    begin
        perform public.claim_knowledge_ingestion_jobs('unauthorized-user', 1, 600);
        raise exception 'Authenticated user unexpectedly claimed worker jobs';
    exception
        when insufficient_privilege then
            null;
    end;

    begin
        perform 1 from public.knowledge_ingestion_jobs;
        raise exception 'Authenticated user unexpectedly read the private job table';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$enqueue$;

set local role service_role;

do $worker$
declare
    v_job record;
    v_second_claim record;
    v_expired_claim record;
    v_completed boolean;
    v_failed boolean;
    v_status text;
    v_attempts integer;
    v_token uuid;
    v_document_id constant uuid := '33333333-3333-4333-8333-333333333333';
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
begin
    select *
      into v_job
      from public.claim_knowledge_ingestion_jobs('worker-test', 1, 600);

    if v_job.job_id is null
       or v_job.document_id <> v_document_id
       or v_job.organization_id <> v_organization_id
       or v_job.lease_token is null
       or v_job.attempts <> 1
       or v_job.source_uri is null then
        raise exception 'Worker claim did not return a valid leased document';
    end if;

    v_failed := public.fail_knowledge_ingestion_job(
        v_job.job_id,
        v_job.lease_token,
        'scanner_unavailable',
        true
    );

    if not v_failed then
        raise exception 'Retryable failure was not persisted';
    end if;

    select status, attempts
      into v_status, v_attempts
      from public.knowledge_ingestion_jobs
     where id = v_job.job_id;

    if v_status <> 'queued' or v_attempts <> 1 then
        raise exception 'Retryable job did not return to queued state';
    end if;

    select status
      into v_status
      from public.knowledge_documents
     where id = v_document_id;

    if v_status <> 'pending' then
        raise exception 'Retryable document did not return to pending state';
    end if;

    update public.knowledge_ingestion_jobs
       set available_at = clock_timestamp() - interval '1 second'
     where id = v_job.job_id;

    select *
      into v_second_claim
      from public.claim_knowledge_ingestion_jobs('worker-test', 1, 600);

    if v_second_claim.job_id <> v_job.job_id
       or v_second_claim.attempts <> 2
       or v_second_claim.lease_token = v_job.lease_token then
        raise exception 'Retry did not issue a new fenced lease';
    end if;

    update public.knowledge_ingestion_jobs
       set lease_expires_at = clock_timestamp() - interval '1 second'
     where id = v_second_claim.job_id
       and lease_token = v_second_claim.lease_token;

    select *
      into v_expired_claim
      from public.claim_knowledge_ingestion_jobs('worker-recovery-test', 1, 600);

    if v_expired_claim.job_id <> v_second_claim.job_id
       or v_expired_claim.attempts <> 3
       or v_expired_claim.lease_token = v_second_claim.lease_token then
        raise exception 'Expired lease was not reclaimed with a new fencing token';
    end if;

    if public.heartbeat_knowledge_ingestion_job(
        v_second_claim.job_id,
        v_second_claim.lease_token,
        600
    ) then
        raise exception 'Stale worker lease unexpectedly renewed after recovery';
    end if;

    v_failed := public.fail_knowledge_ingestion_job(
        v_expired_claim.job_id,
        v_expired_claim.lease_token,
        'invalid_document',
        false
    );

    if not v_failed then
        raise exception 'Terminal failure was not persisted';
    end if;

    select status
      into v_status
      from public.knowledge_ingestion_jobs
     where id = v_job.job_id;

    if v_status <> 'failed' then
        raise exception 'Terminal job status is incorrect';
    end if;

    select status
      into v_status
      from public.knowledge_documents
     where id = v_document_id;

    if v_status <> 'failed' then
        raise exception 'Terminal document status is incorrect';
    end if;
end;
$worker$;

set local role authenticated;

do $reenqueue$
declare
    v_document_id constant uuid := '33333333-3333-4333-8333-333333333333';
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_first_job uuid;
    v_second_job uuid;
begin
    v_first_job := public.enqueue_knowledge_ingestion(
        v_organization_id,
        v_document_id
    );
    v_second_job := public.enqueue_knowledge_ingestion(
        v_organization_id,
        v_document_id
    );

    if v_first_job is null or v_first_job <> v_second_job then
        raise exception 'Re-enqueue after terminal failure is not idempotent';
    end if;
end;
$reenqueue$;

rollback;
