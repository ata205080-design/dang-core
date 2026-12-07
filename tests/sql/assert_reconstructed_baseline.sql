-- Disposable clean-install assertions for the reconstructed seven-file DANG baseline.

do $baseline_catalog$
declare
    v_table_count integer;
    v_rls_count integer;
    v_policy_count integer;
    v_vector_type text;
    v_user_id uuid := '30000000-0000-4000-8000-000000000003';
    v_other_user_id uuid := '40000000-0000-4000-8000-000000000004';
    v_org_id uuid := '10000000-0000-4000-8000-000000000001';
    v_other_org_id uuid := '20000000-0000-4000-8000-000000000002';
begin
    select count(*) into v_table_count
      from pg_tables
     where schemaname = 'public'
       and tablename = any (array[
           'profiles', 'user_settings', 'conversations', 'messages',
           'organizations', 'organization_members', 'departments', 'agents',
           'workflow_registry', 'tool_registry', 'agent_runs', 'audit_events',
           'knowledge_documents', 'knowledge_chunks'
       ]);

    if v_table_count <> 14 then
        raise exception 'Expected 14 DANG baseline tables, found %', v_table_count;
    end if;

    select count(*) into v_rls_count
      from pg_class relation
      join pg_namespace namespace on namespace.oid = relation.relnamespace
     where namespace.nspname = 'public'
       and relation.relkind = 'r'
       and relation.relname = any (array[
           'profiles', 'user_settings', 'conversations', 'messages',
           'organizations', 'organization_members', 'departments', 'agents',
           'workflow_registry', 'tool_registry', 'agent_runs', 'audit_events',
           'knowledge_documents', 'knowledge_chunks'
       ])
       and relation.relrowsecurity;

    if v_rls_count <> 14 then
        raise exception 'Expected RLS on all 14 DANG tables, found %', v_rls_count;
    end if;

    select count(*) into v_policy_count
      from pg_policies
     where schemaname = 'public';

    if v_policy_count < 40 then
        raise exception 'Expected the complete tenant/user policy set, found % policies', v_policy_count;
    end if;

    select format_type(attribute.atttypid, attribute.atttypmod)
      into v_vector_type
      from pg_attribute attribute
     where attribute.attrelid = 'public.knowledge_chunks'::regclass
       and attribute.attname = 'embedding'
       and not attribute.attisdropped;

    if v_vector_type not like '%vector(1024)' then
        raise exception 'Expected knowledge embedding vector(1024), found %', v_vector_type;
    end if;

    if not exists (
        select 1 from pg_trigger
         where tgrelid = 'auth.users'::regclass
           and tgname = 'on_auth_user_created'
           and not tgisinternal
    ) then
        raise exception 'Auth profile creation trigger is missing';
    end if;

    if not exists (
        select 1 from pg_trigger
         where tgrelid = 'public.organization_members'::regclass
           and tgname = 'organization_members_identity_immutable'
           and not tgisinternal
    ) then
        raise exception 'Membership identity immutability trigger is missing';
    end if;

    if not exists (
        select 1 from pg_constraint
         where conrelid = 'public.knowledge_chunks'::regclass
           and conname = 'knowledge_chunks_org_document_fk'
    ) then
        raise exception 'Tenant-scoped knowledge document foreign key is missing';
    end if;

    if not exists (
        select 1 from pg_indexes
         where schemaname = 'public'
           and indexname = 'knowledge_chunks_embedding_hnsw'
    ) then
        raise exception 'Knowledge HNSW index is missing';
    end if;

    insert into auth.users (id, email)
    values
        (v_user_id, 'baseline-user@example.invalid'),
        (v_other_user_id, 'baseline-other@example.invalid');

    if not exists (select 1 from public.profiles where id = v_user_id)
       or not exists (select 1 from public.profiles where id = v_other_user_id) then
        raise exception 'New Auth users were not provisioned with profiles';
    end if;

    insert into public.organizations (id, name, slug, created_by)
    values
        (v_org_id, 'Baseline Tenant One', 'baseline-tenant-one', v_user_id),
        (v_other_org_id, 'Baseline Tenant Two', 'baseline-tenant-two', v_other_user_id);

    insert into public.organization_members (
        organization_id, user_id, role, status
    )
    values
        (v_org_id, v_user_id, 'owner', 'active'),
        (v_other_org_id, v_other_user_id, 'owner', 'active');
end
$baseline_catalog$;

set role authenticated;
select set_config(
    'request.jwt.claim.sub',
    '30000000-0000-4000-8000-000000000003',
    false
);
select set_config('request.jwt.claim.role', 'authenticated', false);

do $baseline_rls$
declare
    v_created_org_id uuid;
begin
    if (select count(*) from public.organizations) <> 1 then
        raise exception 'RLS tenant isolation failed: user can see another organization';
    end if;

    if not private.is_org_member('10000000-0000-4000-8000-000000000001') then
        raise exception 'Active organization membership was not recognized';
    end if;

    if private.is_org_member('20000000-0000-4000-8000-000000000002') then
        raise exception 'Cross-tenant membership check did not fail closed';
    end if;

    if not private.has_org_role(
        '10000000-0000-4000-8000-000000000001',
        array['owner']::text[]
    ) then
        raise exception 'Owner role check failed';
    end if;

    if private.has_org_role(
        '10000000-0000-4000-8000-000000000001',
        array['admin']::text[]
    ) then
        raise exception 'Role check incorrectly elevated owner to admin';
    end if;

    v_created_org_id := public.create_organization(
        'Baseline RPC Organization',
        'baseline-rpc-organization'
    );

    if not private.has_org_role(v_created_org_id, array['owner']::text[]) then
        raise exception 'create_organization did not create an owner membership';
    end if;
end
$baseline_rls$;

reset role;
select set_config('request.jwt.claim.sub', '', false);
select set_config('request.jwt.claim.role', '', false);
