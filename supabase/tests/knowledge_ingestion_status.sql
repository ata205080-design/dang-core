begin;

insert into public.organizations (id)
values ('11111111-1111-4111-8111-111111111111');

insert into auth.users (id)
values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');

insert into public.organization_members (
    organization_id, user_id, role, status
)
values (
    '11111111-1111-4111-8111-111111111111',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    'owner',
    'active'
);

set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $test$
declare
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_document_id constant uuid := '66666666-6666-4666-8666-666666666666';
    v_job_id uuid;
    v_document_status text;
    v_job_status text;
    v_attempts integer;
    v_count integer;
begin
    perform public.create_knowledge_document(
        v_organization_id,
        v_document_id,
        'Status API document',
        v_organization_id::text || '/' || v_document_id::text || '/status.txt',
        repeat('e', 64),
        jsonb_build_object('filename', 'status.txt', 'content_type', 'text/plain')
    );

    v_job_id := public.enqueue_knowledge_ingestion(v_organization_id, v_document_id);
    if v_job_id is null then
        raise exception 'Status test job was not enqueued';
    end if;

    select document_status, job_status, attempts
      into v_document_status, v_job_status, v_attempts
      from public.get_knowledge_document_status(v_organization_id, v_document_id);

    if v_document_status <> 'pending'
       or v_job_status <> 'queued'
       or v_attempts <> 0 then
        raise exception 'Queued document status is incorrect';
    end if;

    select count(*)
      into v_count
      from public.get_knowledge_document_status(
          '22222222-2222-4222-8222-222222222222',
          v_document_id
      );

    if v_count <> 0 then
        raise exception 'Status RPC returned a cross-tenant document';
    end if;

    select count(*)
      into v_count
      from public.get_knowledge_document_status(
          v_organization_id,
          '77777777-7777-4777-8777-777777777777'
      );

    if v_count <> 0 then
        raise exception 'Status RPC returned a missing document';
    end if;
end;
$test$;

rollback;
