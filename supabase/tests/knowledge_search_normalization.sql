begin;

insert into public.organizations (id)
values
    ('11111111-1111-4111-8111-111111111111'),
    ('22222222-2222-4222-8222-222222222222');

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

insert into public.knowledge_documents (
    id, organization_id, title, source_type, status
)
values
    (
        '33333333-3333-4333-8333-333333333333',
        '11111111-1111-4111-8111-111111111111',
        'Persian and Arabic policy',
        'text',
        'ready'
    ),
    (
        '44444444-4444-4444-8444-444444444444',
        '22222222-2222-4222-8222-222222222222',
        'Other tenant policy',
        'text',
        'ready'
    );

insert into public.knowledge_chunks (
    id, organization_id, document_id, chunk_index, content, metadata
)
values
    (
        '55555555-5555-4555-8555-555555555555',
        '11111111-1111-4111-8111-111111111111',
        '33333333-3333-4333-8333-333333333333',
        0,
        'کتاب یونی می رود اداره',
        '{}'::jsonb
    ),
    (
        '66666666-6666-4666-8666-666666666666',
        '11111111-1111-4111-8111-111111111111',
        '33333333-3333-4333-8333-333333333333',
        1,
        E'إِدارة الموارد البشريَّة',
        '{}'::jsonb
    ),
    (
        '77777777-7777-4777-8777-777777777777',
        '22222222-2222-4222-8222-222222222222',
        '44444444-4444-4444-8444-444444444444',
        0,
        'کتاب یونی می رود اداره',
        '{}'::jsonb
    );

set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $test$
declare
    normalized text;
    result_count integer;
    result_id uuid;
begin
    normalized := public.normalize_knowledge_search_text(
        E'  كتاب يوني مي رود إدارة  '
    );
    if normalized <> 'کتاب یونی می رود اداره' then
        raise exception 'Persian/Arabic normalization mismatch: %', normalized;
    end if;

    normalized := public.normalize_knowledge_search_text(
        E'إِدارة الموارد البشريَّة'
    );
    if normalized <> 'اداره الموارد البشریه' then
        raise exception 'Arabic normalization mismatch: %', normalized;
    end if;

    normalized := public.normalize_knowledge_search_text(
        E'  كِتاب\tيوني\nمي رود  '
    );
    if normalized <> 'کتاب یونی می رود' then
        raise exception 'Diacritic or whitespace normalization mismatch: %', normalized;
    end if;

    select count(*), (array_agg(chunk_id))[1]
      into result_count, result_id
      from public.search_knowledge_chunks_lexical(
          '11111111-1111-4111-8111-111111111111',
          E'كتاب يوني مي رود إدارة',
          10,
          null
      );

    if result_count <> 1
       or result_id <> '55555555-5555-4555-8555-555555555555' then
        raise exception 'Persian lexical search failed or returned cross-tenant rows';
    end if;

    select count(*), (array_agg(chunk_id))[1]
      into result_count, result_id
      from public.search_knowledge_chunks_lexical(
          '11111111-1111-4111-8111-111111111111',
          E'إدارة الموارد البشرية',
          10,
          null
      );

    if result_count <> 1
       or result_id <> '66666666-6666-4666-8666-666666666666' then
        raise exception 'Arabic lexical search failed';
    end if;
end;
$test$;

rollback;
