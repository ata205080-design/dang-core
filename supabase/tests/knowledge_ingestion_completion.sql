-- Contract checks for 20261128125959_dang_knowledge_ingestion_completion.sql.
-- Run after applying the migration in an isolated Supabase test project.
begin;

do $$
declare
    required_name text;
begin
    foreach required_name in array array[
        'knowledge_ingestion_jobs',
        'knowledge_documents_org_content_hash_unique',
        'knowledge_ingestion_jobs_one_active_per_document'
    ] loop
        if not exists (
            select 1
              from pg_class c
              join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public'
               and c.relname = required_name
        ) then
            raise exception 'Missing knowledge ingestion object: %', required_name;
        end if;
    end loop;

    if not exists (
        select 1 from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'public'
          and c.relname = 'knowledge_ingestion_jobs'
          and c.relrowsecurity
    ) then
        raise exception 'Knowledge ingestion jobs must have RLS enabled';
    end if;

    if to_regprocedure('public.create_knowledge_document(uuid,uuid,text,text,text,jsonb)') is null
       or to_regprocedure('public.enqueue_knowledge_ingestion(uuid,uuid)') is null
       or to_regprocedure('public.claim_knowledge_ingestion_jobs(text,integer,integer)') is null
       or to_regprocedure('public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb)') is null
       or to_regprocedure('public.search_knowledge_chunks_v2(uuid,extensions.vector,integer,uuid)') is null
       or to_regprocedure('public.search_knowledge_chunks_lexical(uuid,text,integer,uuid)') is null then
        raise exception 'One or more knowledge ingestion RPCs are missing';
    end if;

    if (
        select pg_get_constraintdef(oid)
          from pg_constraint
         where conrelid = 'public.organizations'::regclass
           and conname = 'organizations_default_locale_check'
    ) like '%ARRAY%' then
        raise exception 'Organization locale must not be restricted to a fixed language list';
    end if;

    if (
        select pg_get_constraintdef(oid)
          from pg_constraint
         where conrelid = 'public.agents'::regclass
           and conname = 'agents_model_provider_check'
    ) not like '%managed%' or (
        select pg_get_constraintdef(oid)
          from pg_constraint
         where conrelid = 'public.agents'::regclass
           and conname = 'agents_model_provider_check'
    ) like '%openai-compatible%' then
        raise exception 'Agent model provider constraint must enforce Google-only runtime providers';
    end if;

    if not exists (
        select 1
          from pg_attrdef d
          join pg_attribute a on a.attrelid = d.adrelid and a.attnum = d.adnum
         where d.adrelid = 'public.organizations'::regclass
           and a.attname = 'default_locale'
           and pg_get_expr(d.adbin, d.adrelid) = '''auto''::text'
    ) then
        raise exception 'Organization default locale must be auto-detected by default';
    end if;

    if position(
        'raise invalid_parameter_value' in
        pg_get_functiondef('public.create_knowledge_document(uuid,uuid,text,text,text,jsonb)'::regprocedure)
    ) = 0 then
        raise exception 'Knowledge document input validation must reject invalid parameters';
    end if;

    if not exists (
        select 1
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'private'
           and p.proname = 'has_active_knowledge_ingestion_job'
           and pg_get_function_identity_arguments(p.oid) = 'p_organization_id uuid, p_document_id uuid'
    ) then
        raise exception 'Private active-job guard function is missing';
    end if;

    if not exists (
        select 1
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public'
           and p.proname = 'begin_knowledge_document_ingestion'
           and p.prosrc like '%has_active_knowledge_ingestion_job%'
    ) then
        raise exception 'Legacy ingestion must use the private active-job guard';
    end if;

    if not has_function_privilege(
        'authenticated',
        'private.has_active_knowledge_ingestion_job(uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Authenticated RPC execution requires the private active-job guard';
    end if;

    if exists (
        select 1
          from information_schema.role_table_grants
         where table_schema = 'public'
           and grantee in ('anon','authenticated')
           and privilege_type = 'TRUNCATE'
    ) then
        raise exception 'Client roles must not hold TRUNCATE privileges because TRUNCATE bypasses RLS';
    end if;

    if has_table_privilege(
        'authenticated', 'public.knowledge_ingestion_jobs', 'select'
    ) then
        raise exception 'Authenticated users must not read raw worker lease records';
    end if;

    if has_function_privilege(
        'anon',
        'public.enqueue_knowledge_ingestion(uuid,uuid)',
        'EXECUTE'
    ) or has_function_privilege(
        'anon',
        'public.get_knowledge_document_status(uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Anonymous users must not access ingestion queue RPCs';
    end if;

    if has_function_privilege(
        'anon',
        'public.claim_knowledge_ingestion_jobs(text,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Anonymous users must not claim ingestion jobs';
    end if;

    if has_function_privilege(
        'authenticated',
        'public.claim_knowledge_ingestion_jobs(text,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Authenticated users must not claim ingestion jobs';
    end if;

    if not has_function_privilege(
        'service_role',
        'public.claim_knowledge_ingestion_jobs(text,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Trusted worker role must be able to claim ingestion jobs';
    end if;

    if has_function_privilege(
        'anon',
        'public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.replace_knowledge_document_chunks_from_worker(uuid,uuid,jsonb)',
        'EXECUTE'
    ) then
        raise exception 'Only trusted workers may use the worker chunk replacement RPC';
    end if;
end;
$$;

rollback;
