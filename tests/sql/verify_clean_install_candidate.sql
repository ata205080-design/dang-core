-- Assertions for the disposable clean-install baseline candidate.
DO $verify$
DECLARE
    v_tables integer;
    v_policies integer;
    v_rls integer;
    v_constraints integer;
    v_indexes integer;
    v_functions integer;
    v_triggers integer;
BEGIN
    SELECT count(*) INTO v_tables
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind = 'r'
       AND c.relname = ANY (ARRAY[
           'agent_runs','agents','audit_events','conversations','departments',
           'knowledge_chunks','knowledge_documents','messages','organization_members',
           'organizations','profiles','tool_registry','user_settings','workflow_registry'
       ]);
    IF v_tables <> 14 THEN
        RAISE EXCEPTION 'expected 14 core tables, found %', v_tables;
    END IF;

    SELECT count(*) INTO v_policies FROM pg_policies WHERE schemaname = 'public';
    IF v_policies <> 48 THEN
        RAISE EXCEPTION 'expected 48 public RLS policies, found %', v_policies;
    END IF;

    SELECT count(*) INTO v_rls
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity;
    IF v_rls <> 14 THEN
        RAISE EXCEPTION 'expected RLS enabled on all 14 core tables, found %', v_rls;
    END IF;

    SELECT count(*) INTO v_constraints
      FROM pg_constraint con
      JOIN pg_class c ON c.oid = con.conrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public';
    IF v_constraints <> 75 THEN
        RAISE EXCEPTION 'expected 75 public constraints, found %', v_constraints;
    END IF;

    SELECT count(*) INTO v_indexes FROM pg_indexes WHERE schemaname = 'public';
    IF v_indexes <> 48 THEN
        RAISE EXCEPTION 'expected 48 public indexes, found %', v_indexes;
    END IF;

    SELECT count(*) INTO v_functions
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname IN ('public','private') AND p.prokind = 'f';
    IF v_functions <> 8 THEN
        RAISE EXCEPTION 'expected 8 public/private baseline functions, found %', v_functions;
    END IF;

    SELECT count(*) INTO v_triggers
      FROM pg_trigger g
      JOIN pg_class c ON c.oid = g.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND NOT g.tgisinternal;
    IF v_triggers <> 10 THEN
        RAISE EXCEPTION 'expected 10 public application triggers, found %', v_triggers;
    END IF;

    IF has_table_privilege('anon', 'public.conversations', 'SELECT')
       OR has_table_privilege('anon', 'public.messages', 'INSERT')
       OR has_table_privilege('anon', 'public.profiles', 'UPDATE')
       OR has_table_privilege('anon', 'public.user_settings', 'DELETE') THEN
        RAISE EXCEPTION 'anon unexpectedly has direct privileges on a sensitive core table';
    END IF;

    IF NOT has_table_privilege('authenticated', 'public.conversations', 'SELECT')
       OR NOT has_table_privilege('authenticated', 'public.conversations', 'INSERT')
       OR NOT has_table_privilege('authenticated', 'public.agent_runs', 'SELECT')
       OR NOT has_table_privilege('authenticated', 'public.organizations', 'UPDATE') THEN
        RAISE EXCEPTION 'authenticated core table grants are incomplete';
    END IF;

    IF has_table_privilege('authenticated', 'public.agent_runs', 'INSERT')
       OR has_table_privilege('authenticated', 'public.audit_events', 'INSERT')
       OR has_table_privilege('authenticated', 'public.organizations', 'DELETE') THEN
        RAISE EXCEPTION 'authenticated has a table privilege beyond the reviewed RLS command surface';
    END IF;

    IF NOT has_table_privilege('service_role', 'public.organizations', 'INSERT')
       OR NOT has_table_privilege('service_role', 'public.knowledge_chunks', 'SELECT') THEN
        RAISE EXCEPTION 'server-side service_role table grants are incomplete';
    END IF;

    IF NOT has_schema_privilege('authenticated', 'private', 'USAGE')
       OR has_schema_privilege('anon', 'private', 'USAGE')
       OR has_schema_privilege('service_role', 'private', 'USAGE') THEN
        RAISE EXCEPTION 'private schema usage grants do not match the reviewed contract';
    END IF;

    IF NOT has_function_privilege('authenticated', 'private.has_org_role(uuid,text[])', 'EXECUTE')
       OR NOT has_function_privilege('authenticated', 'private.is_org_member(uuid)', 'EXECUTE')
       OR has_function_privilege('anon', 'private.has_org_role(uuid,text[])', 'EXECUTE')
       OR has_function_privilege('service_role', 'private.is_org_member(uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION 'private helper function grants do not match the reviewed contract';
    END IF;

    IF NOT has_sequence_privilege('service_role', 'public.audit_events_id_seq', 'USAGE')
       OR has_sequence_privilege('authenticated', 'public.audit_events_id_seq', 'USAGE')
       OR has_sequence_privilege('anon', 'public.audit_events_id_seq', 'USAGE') THEN
        RAISE EXCEPTION 'audit sequence grants do not match the reviewed contract';
    END IF;

    IF private.is_org_member('00000000-0000-0000-0000-000000000001'::uuid)
       OR private.has_org_role(
           '00000000-0000-0000-0000-000000000001'::uuid,
           ARRAY['owner']::text[]
       ) THEN
        RAISE EXCEPTION 'membership helpers must fail closed without an authenticated subject';
    END IF;
END
$verify$;

-- Verify default ACLs by creating objects under each object owner.
CREATE TABLE public.__acl_probe_postgres (id integer);
CREATE FUNCTION public.__acl_probe_postgres_fn() RETURNS integer
LANGUAGE sql AS $probe$ SELECT 1 $probe$;
CREATE SEQUENCE public.__acl_probe_postgres_seq;

GRANT CREATE, USAGE ON SCHEMA public TO supabase_admin;
SET ROLE supabase_admin;
CREATE TABLE public.__acl_probe_admin (id integer);
CREATE FUNCTION public.__acl_probe_admin_fn() RETURNS integer
LANGUAGE sql AS $probe$ SELECT 1 $probe$;
CREATE SEQUENCE public.__acl_probe_admin_seq;
RESET ROLE;

DO $acl_verify$
BEGIN
    IF has_table_privilege('anon', 'public.__acl_probe_postgres', 'SELECT')
       OR has_table_privilege('authenticated', 'public.__acl_probe_postgres', 'SELECT')
       OR has_table_privilege('service_role', 'public.__acl_probe_postgres', 'SELECT')
       OR has_table_privilege('anon', 'public.__acl_probe_admin', 'SELECT')
       OR has_table_privilege('authenticated', 'public.__acl_probe_admin', 'SELECT')
       OR has_table_privilege('service_role', 'public.__acl_probe_admin', 'SELECT') THEN
        RAISE EXCEPTION 'default table ACLs are not least-privilege for both object owners';
    END IF;

    IF has_function_privilege('anon', 'public.__acl_probe_postgres_fn()', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.__acl_probe_postgres_fn()', 'EXECUTE')
       OR has_function_privilege('service_role', 'public.__acl_probe_postgres_fn()', 'EXECUTE')
       OR has_function_privilege('anon', 'public.__acl_probe_admin_fn()', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.__acl_probe_admin_fn()', 'EXECUTE')
       OR has_function_privilege('service_role', 'public.__acl_probe_admin_fn()', 'EXECUTE') THEN
        RAISE EXCEPTION 'default function ACLs are not least-privilege for both object owners';
    END IF;

    IF has_sequence_privilege('anon', 'public.__acl_probe_postgres_seq', 'USAGE')
       OR has_sequence_privilege('authenticated', 'public.__acl_probe_postgres_seq', 'USAGE')
       OR has_sequence_privilege('service_role', 'public.__acl_probe_postgres_seq', 'USAGE')
       OR has_sequence_privilege('anon', 'public.__acl_probe_admin_seq', 'USAGE')
       OR has_sequence_privilege('authenticated', 'public.__acl_probe_admin_seq', 'USAGE')
       OR has_sequence_privilege('service_role', 'public.__acl_probe_admin_seq', 'USAGE') THEN
        RAISE EXCEPTION 'default sequence ACLs are not least-privilege for both object owners';
    END IF;
END
$acl_verify$;

DROP FUNCTION public.__acl_probe_postgres_fn();
DROP FUNCTION public.__acl_probe_admin_fn();
DROP TABLE public.__acl_probe_postgres;
DROP TABLE public.__acl_probe_admin;
DROP SEQUENCE public.__acl_probe_postgres_seq;
DROP SEQUENCE public.__acl_probe_admin_seq;

SELECT 'clean-install baseline candidate verification passed' AS result;
