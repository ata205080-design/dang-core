-- Contract tests for 20261203180000_dang_firebase_uid_membership_expansion.sql.
-- Run only after the disposable clean-install baseline candidate and this migration.

DO $firebase_membership_test$
DECLARE
    v_org_id uuid;
    v_other_org_id uuid := 'a2000000-0000-4000-8000-000000000002'::uuid;
    v_uid text := 'firebase-contract-test-uid';
    v_count integer;
    v_role text;
    v_policy text;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'public.organization_members'::regclass
          AND attname = 'firebase_uid'
          AND NOT attisdropped
          AND atttypid = 'text'::regtype
    ) THEN
        RAISE EXCEPTION 'organization_members.firebase_uid TEXT column is missing';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'public.organization_members'::regclass
          AND attname = 'user_id'
          AND NOT attisdropped
          AND attnotnull
    ) THEN
        RAISE EXCEPTION 'legacy organization_members.user_id must remain nullable during expand';
    END IF;

    IF NOT (
        SELECT relrowsecurity
        FROM pg_class
        WHERE oid = 'public.firebase_users'::regclass
    ) THEN
        RAISE EXCEPTION 'firebase_users must have RLS enabled';
    END IF;

    IF has_table_privilege('anon', 'public.firebase_users', 'SELECT')
       OR has_table_privilege('authenticated', 'public.firebase_users', 'SELECT')
       OR has_table_privilege('service_role', 'public.firebase_users', 'SELECT')
       OR has_table_privilege('anon', 'public.firebase_users', 'INSERT')
       OR has_table_privilege('authenticated', 'public.firebase_users', 'INSERT')
       OR has_table_privilege('service_role', 'public.firebase_users', 'INSERT') THEN
        RAISE EXCEPTION 'firebase_users must not have direct table grants';
    END IF;

    IF NOT has_function_privilege(
        'service_role',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) OR has_function_privilege(
        'anon',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) OR has_function_privilege(
        'authenticated',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'membership resolver must be executable only by service_role';
    END IF;

    IF NOT has_function_privilege(
        'postgres',
        'private.is_firebase_org_member(text,uuid)',
        'EXECUTE'
    ) OR NOT has_function_privilege(
        'postgres',
        'private.has_firebase_org_role(text,uuid,text[])',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'private Firebase membership helpers are missing';
    END IF;

    SELECT with_check INTO v_policy
      FROM pg_policies
     WHERE schemaname = 'public'
       AND tablename = 'organization_members'
       AND policyname = 'organization_members_insert_admin';
    IF v_policy IS NULL OR v_policy NOT ILIKE '%firebase_uid IS NULL%' THEN
        RAISE EXCEPTION 'authenticated member insert policy must reject Firebase bindings';
    END IF;

    SELECT with_check INTO v_policy
      FROM pg_policies
     WHERE schemaname = 'public'
       AND tablename = 'organization_members'
       AND policyname = 'organization_members_update_admin';
    IF v_policy IS NULL OR v_policy NOT ILIKE '%firebase_uid IS NULL%' THEN
        RAISE EXCEPTION 'authenticated member update policy must reject Firebase bindings';
    END IF;

    INSERT INTO auth.users (id)
    VALUES ('a2000000-0000-4000-8000-000000000001'::uuid);

    INSERT INTO public.organizations (name, slug, status, created_by)
    VALUES (
        'Firebase Contract Test',
        'firebase-contract-test-org',
        'active',
        'a2000000-0000-4000-8000-000000000001'::uuid
    )
    RETURNING id INTO v_org_id;

    INSERT INTO public.firebase_users (firebase_uid)
    VALUES (v_uid);

    INSERT INTO public.organization_members (
        organization_id, user_id, firebase_uid, role, status
    )
    VALUES (v_org_id, NULL, v_uid, 'operator', 'active');

    IF NOT private.is_firebase_org_member(v_uid, v_org_id) THEN
        RAISE EXCEPTION 'active Firebase membership was not recognized';
    END IF;

    IF NOT private.has_firebase_org_role(v_uid, v_org_id, ARRAY['operator']::text[]) THEN
        RAISE EXCEPTION 'active Firebase role was not recognized';
    END IF;

    IF private.has_firebase_org_role(v_uid, v_org_id, ARRAY['owner']::text[]) THEN
        RAISE EXCEPTION 'Firebase role helper granted an unassigned role';
    END IF;

    PERFORM pg_catalog.set_config('request.jwt.claim.role', 'service_role', true);
    SELECT count(*), max(role)
      INTO v_count, v_role
      FROM public.resolve_firebase_chat_membership(v_uid, v_org_id);
    IF v_count <> 1 OR v_role <> 'operator' THEN
        RAISE EXCEPTION 'service resolver did not return the active Firebase membership';
    END IF;

    SELECT count(*) INTO v_count
      FROM public.resolve_firebase_chat_membership(v_uid, v_other_org_id);
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'cross-organization Firebase membership lookup was not denied';
    END IF;

    PERFORM pg_catalog.set_config('request.jwt.claim.role', 'authenticated', true);
    BEGIN
        PERFORM 1 FROM public.resolve_firebase_chat_membership(v_uid, v_org_id);
        RAISE EXCEPTION 'authenticated JWT role unexpectedly executed the service-only resolver';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    PERFORM pg_catalog.set_config('request.jwt.claim.role', 'service_role', true);

    UPDATE public.organization_members
       SET status = 'suspended'
     WHERE organization_id = v_org_id
       AND firebase_uid = v_uid;
    IF private.is_firebase_org_member(v_uid, v_org_id)
       OR private.has_firebase_org_role(v_uid, v_org_id, ARRAY['operator']::text[]) THEN
        RAISE EXCEPTION 'suspended Firebase membership remained authorized';
    END IF;
    SELECT count(*) INTO v_count
      FROM public.resolve_firebase_chat_membership(v_uid, v_org_id);
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'suspended Firebase membership was returned by resolver';
    END IF;

    UPDATE public.organization_members
       SET status = 'active'
     WHERE organization_id = v_org_id
       AND firebase_uid = v_uid;
    UPDATE public.organizations SET status = 'suspended' WHERE id = v_org_id;
    IF private.is_firebase_org_member(v_uid, v_org_id) THEN
        RAISE EXCEPTION 'membership in suspended organization remained authorized';
    END IF;
    SELECT count(*) INTO v_count
      FROM public.resolve_firebase_chat_membership(v_uid, v_org_id);
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'membership in suspended organization was returned';
    END IF;

    BEGIN
        DELETE FROM public.firebase_users WHERE firebase_uid = v_uid;
        RAISE EXCEPTION 'firebase_users deletion unexpectedly removed a member';
    EXCEPTION WHEN foreign_key_violation THEN
        NULL;
    END;
    IF NOT EXISTS (SELECT 1 FROM public.firebase_users WHERE firebase_uid = v_uid)
       OR NOT EXISTS (
           SELECT 1 FROM public.organization_members
           WHERE organization_id = v_org_id AND firebase_uid = v_uid
       ) THEN
        RAISE EXCEPTION 'Firebase identity deletion damaged membership history';
    END IF;

    IF auth.role() IS DISTINCT FROM 'service_role' THEN
        RAISE EXCEPTION 'test JWT role context was not set';
    END IF;
END
$firebase_membership_test$;

SELECT 'Firebase UID membership expansion contract passed' AS result;
