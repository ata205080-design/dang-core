begin;

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');

insert into public.organizations (id)
values
    ('11111111-1111-4111-8111-111111111111'),
    ('22222222-2222-4222-8222-222222222222');

insert into public.organization_members (organization_id, user_id, role, status)
values
    ('11111111-1111-4111-8111-111111111111', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'owner', 'active'),
    ('22222222-2222-4222-8222-222222222222', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'owner', 'active');

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $function$
    select exists (
        select 1
          from public.organization_members membership
         where membership.organization_id = p_org_id
           and membership.user_id = auth.uid()
           and membership.status = 'active'
    );
$function$;

create or replace function private.has_org_role(p_org_id uuid, p_roles text[])
returns boolean
language sql
stable
security definer
set search_path = ''
as $function$
    select exists (
        select 1
          from public.organization_members membership
         where membership.organization_id = p_org_id
           and membership.user_id = auth.uid()
           and membership.status = 'active'
           and membership.role = any(p_roles)
    );
$function$;

grant usage on schema private to authenticated;
grant execute on function private.is_org_member(uuid) to authenticated;
grant execute on function private.has_org_role(uuid, text[]) to authenticated;

set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', true);

do $tenant_a$
declare
    v_document_id constant uuid := '33333333-3333-4333-8333-333333333333';
    v_org_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_count integer;
begin
    perform public.create_knowledge_document(
        v_org_id,
        v_document_id,
        'Warehouse inventory policy',
        v_org_id::text || '/' || v_document_id::text || '/inventory.txt',
        repeat('a', 64),
        jsonb_build_object('filename', 'inventory.txt')
    );
    perform public.begin_knowledge_document_ingestion(v_document_id);
    perform public.replace_knowledge_document_chunks(
        v_org_id,
        v_document_id,
        jsonb_build_array(jsonb_build_object(
            'ordinal', 0,
            'content', 'Warehouse inventory policy requires SKU verification.',
            'token_count', 7,
            'embedding', jsonb_build_array(0.1, 0.2, 0.3, 0.4),
            'metadata', jsonb_build_object('language_primary', 'en')
        ))
    );

    select count(*) into v_count
      from public.knowledge_documents
     where organization_id = v_org_id and id = v_document_id;
    if v_count <> 1 then
        raise exception 'A tenant member must read their own knowledge document';
    end if;

    select count(*) into v_count
      from public.search_knowledge_chunks_lexical(v_org_id, 'warehouse inventory policy', 5, null);
    if v_count <> 1 then
        raise exception 'A tenant member must retrieve their own knowledge chunk';
    end if;
end;
$tenant_a$;

select set_config('request.jwt.claim.sub', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', true);

do $tenant_b$
declare
    v_org_a constant uuid := '11111111-1111-4111-8111-111111111111';
    v_document_a constant uuid := '33333333-3333-4333-8333-333333333333';
    v_count integer;
begin
    select count(*) into v_count
      from public.knowledge_documents
     where organization_id = v_org_a and id = v_document_a;
    if v_count <> 0 then
        raise exception 'Cross-tenant knowledge document rows must be hidden by RLS';
    end if;

    select count(*) into v_count
      from public.search_knowledge_chunks_lexical(v_org_a, 'warehouse inventory policy', 5, null);
    if v_count <> 0 then
        raise exception 'Cross-tenant lexical retrieval must return no chunks';
    end if;

    begin
        perform public.create_knowledge_document(
            v_org_a,
            '44444444-4444-4444-8444-444444444444',
            'Unauthorized document',
            v_org_a::text || '/44444444-4444-4444-8444-444444444444/unauthorized.txt',
            repeat('b', 64),
            jsonb_build_object('filename', 'unauthorized.txt')
        );
        raise exception 'Cross-tenant document creation unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$tenant_b$;

rollback;
