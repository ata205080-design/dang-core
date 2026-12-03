begin;

-- Catalog audit for feature-owned tables created by the active migration chain.
-- Baseline-owned relations are intentionally excluded until their authoritative
-- schema/RLS contract is recovered and approved.
do $tenant_table_rls_audit$
declare
    v_expected record;
    v_table_oid oid;
    v_rls_enabled boolean;
    v_public_policy boolean;
    v_anon_policy boolean;
    v_public_table_grant boolean;
begin
    for v_expected in
        select table_name
          from (values
            ('account_deletion_requests'),
            ('agent_conversation_receipts'),
            ('agent_message_receipts'),
            ('agent_operations'),
            ('agent_outbox'),
            ('agent_run_checkpoints'),
            ('agent_run_leases'),
            ('agent_run_resume_requests'),
            ('agent_run_steps'),
            ('approval_execution_payloads'),
            ('approval_requests'),
            ('billing_ledger_entries'),
            ('billing_plans'),
            ('billing_provider_events'),
            ('billing_usage_rates'),
            ('billing_usage_records'),
            ('conversation_memory'),
            ('execution_idempotency'),
            ('knowledge_ingestion_jobs'),
            ('organization_subscriptions')
          ) as expected(table_name)
    loop
        select c.oid, c.relrowsecurity
          into v_table_oid, v_rls_enabled
          from pg_class c
          join pg_namespace n on n.oid = c.relnamespace
         where n.nspname = 'public'
           and c.relname = v_expected.table_name
           and c.relkind in ('r', 'p');

        if v_table_oid is null then
            raise exception 'Expected feature-owned table is missing: public.%', v_expected.table_name;
        end if;
        if not v_rls_enabled then
            raise exception 'Feature-owned table has RLS disabled: public.%', v_expected.table_name;
        end if;

        select exists (
            select 1
              from pg_policy p
             where p.polrelid = v_table_oid
               and 0 = any(p.polroles)
        ) into v_public_policy;

        if v_public_policy then
            raise exception 'PUBLIC policy found on feature-owned table: public.%', v_expected.table_name;
        end if;

        select exists (
            select 1
              from pg_policy p
             where p.polrelid = v_table_oid
               and (select oid from pg_roles where rolname = 'anon') = any(p.polroles)
        ) into v_anon_policy;

        if v_anon_policy then
            raise exception 'anon policy found on feature-owned table: public.%', v_expected.table_name;
        end if;

        if has_table_privilege('anon', v_table_oid, 'SELECT')
           or has_table_privilege('anon', v_table_oid, 'INSERT')
           or has_table_privilege('anon', v_table_oid, 'UPDATE')
           or has_table_privilege('anon', v_table_oid, 'DELETE') then
            raise exception 'anon has direct table privileges on feature-owned table: public.%', v_expected.table_name;
        end if;

        select exists (
            select 1
              from pg_class c
              cross join lateral aclexplode(coalesce(
                  c.relacl,
                  acldefault('r', c.relowner)
              )) acl
             where c.oid = v_table_oid
               and acl.grantee = 0
               and acl.privilege_type in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER')
        ) into v_public_table_grant;

        if v_public_table_grant then
            raise exception 'PUBLIC table grant found on feature-owned table: public.%', v_expected.table_name;
        end if;
    end loop;

    raise notice 'Verified RLS and anon/PUBLIC table access for all 20 feature-owned tables.';
end;
$tenant_table_rls_audit$;

rollback;
