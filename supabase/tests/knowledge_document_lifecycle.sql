begin;

insert into public.organizations (id)
values
    ('11111111-1111-4111-8111-111111111111'),
    ('22222222-2222-4222-8222-222222222222');

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('dddddddd-dddd-4ddd-8ddd-dddddddddddd');

insert into public.organization_members (
    organization_id, user_id, role, status
)
values
    (
        '11111111-1111-4111-8111-111111111111',
        'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        'owner',
        'active'
    ),
    (
        '22222222-2222-4222-8222-222222222222',
        'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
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
    v_other_organization_id constant uuid := '22222222-2222-4222-8222-222222222222';
    v_document_id constant uuid := '33333333-3333-4333-8333-333333333333';
    v_failed_document_id constant uuid := '44444444-4444-4444-8444-444444444444';
    v_organization_result uuid;
    v_status text;
    v_dense_count integer;
    v_lexical_count integer;
    v_result_id uuid;
    v_chunks jsonb;
    v_bad_chunks jsonb;
begin
    v_organization_result := public.create_knowledge_document(
        v_organization_id,
        v_document_id,
        'Employee leave policy',
        v_organization_id::text || '/' || v_document_id::text || '/leave-policy.pdf',
        repeat('a', 64),
        jsonb_build_object(
            'filename', 'leave-policy.pdf',
            'content_type', 'application/pdf',
            'size_bytes', 2048
        )
    );

    if v_organization_result <> v_document_id then
        raise exception 'Document creation returned an unexpected ID';
    end if;

    v_organization_result := public.begin_knowledge_document_ingestion(v_document_id);
    if v_organization_result <> v_organization_id then
        raise exception 'Document ingestion did not return its tenant ID';
    end if;

    v_chunks := jsonb_build_array(
        jsonb_build_object(
            'ordinal', 0,
            'content', 'Annual leave policy grants 20 paid days.',
            'token_count', 8,
            'embedding', jsonb_build_array(0.1, 0.2, 0.3, 0.4)
        ),
        jsonb_build_object(
            'ordinal', 1,
            'content', 'Manager approval is required for leave.',
            'token_count', 7,
            'embedding', jsonb_build_array(0.2, 0.3, 0.4, 0.5)
        )
    );

    perform public.replace_knowledge_document_chunks(
        v_organization_id,
        v_document_id,
        v_chunks
    );

    select status
      into v_status
      from public.knowledge_documents
     where id = v_document_id
       and organization_id = v_organization_id;

    if v_status <> 'ready' then
        raise exception 'Document was not atomically marked ready';
    end if;

    select count(*)
      into v_dense_count
      from public.search_knowledge_chunks_v2(
          v_organization_id,
          '[0.1,0.2,0.3,0.4]'::extensions.vector,
          10,
          v_document_id
      );

    if v_dense_count <> 2 then
        raise exception 'Dense search did not return both persisted chunks';
    end if;

    select count(*), (array_agg(chunk_id))[1]
      into v_lexical_count, v_result_id
      from public.search_knowledge_chunks_lexical(
          v_organization_id,
          'annual leave policy',
          10,
          v_document_id
      );

    if v_lexical_count <> 1
       or v_result_id is null then
        raise exception 'Lexical search did not return the relevant chunk';
    end if;

    select count(*)
      into v_dense_count
      from public.search_knowledge_chunks_v2(
          v_other_organization_id,
          '[0.1,0.2,0.3,0.4]'::extensions.vector,
          10,
          null
      );

    if v_dense_count <> 0 then
        raise exception 'Dense search returned a cross-tenant result';
    end if;

    perform public.begin_knowledge_document_ingestion(v_document_id);
    v_bad_chunks := jsonb_build_array(
        jsonb_build_object(
            'ordinal', 0,
            'content', 'Replacement one',
            'token_count', 2,
            'embedding', jsonb_build_array(0.1, 0.2, 0.3, 0.4)
        ),
        jsonb_build_object(
            'ordinal', 0,
            'content', 'Duplicate ordinal',
            'token_count', 2,
            'embedding', jsonb_build_array(0.2, 0.3, 0.4, 0.5)
        )
    );

    begin
        perform public.replace_knowledge_document_chunks(
            v_organization_id,
            v_document_id,
            v_bad_chunks
        );
        raise exception 'Invalid chunk replacement unexpectedly succeeded';
    exception
        when invalid_parameter_value then
            null;
    end;

    select count(*)
      into v_dense_count
      from public.knowledge_chunks
     where organization_id = v_organization_id
       and document_id = v_document_id;

    if v_dense_count <> 2 then
        raise exception 'Failed chunk replacement deleted previously committed chunks';
    end if;

    perform public.create_knowledge_document(
        v_organization_id,
        v_failed_document_id,
        'Failed import',
        v_organization_id::text || '/' || v_failed_document_id::text || '/failed.txt',
        repeat('b', 64),
        jsonb_build_object('filename', 'failed.txt')
    );
    perform public.begin_knowledge_document_ingestion(v_failed_document_id);

    if not public.fail_knowledge_document_ingestion(v_failed_document_id) then
        raise exception 'Document failure transition was not persisted';
    end if;

    select status
      into v_status
      from public.knowledge_documents
     where id = v_failed_document_id;

    if v_status <> 'failed' then
        raise exception 'Document failure status is incorrect';
    end if;
end;
$test$;

rollback;
