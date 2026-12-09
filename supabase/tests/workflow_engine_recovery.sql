begin;

do $$
declare
    v_org uuid := '77777777-7777-4777-8777-777777777777';
    v_actor uuid := '88888888-8888-4888-8888-888888888888';
    v_registry uuid := '99999999-9999-4999-8999-999999999999';
    v_safe_definition jsonb := '{
      "schema_version": 1,
      "workflow_key": "recovery.test",
      "version": 1,
      "trigger": "manual",
      "nodes": [
        {"node_id":"safe_step","kind":"transform","depends_on":[],"config":{"mapping":{"state":"new"}}},
        {"node_id":"finish","kind":"terminal","depends_on":["safe_step"],"config":{"outcome":"success"}}
      ]
    }'::jsonb;
    v_exhausted_definition jsonb := '{
      "schema_version": 1,
      "workflow_key": "recovery.test",
      "version": 2,
      "trigger": "manual",
      "nodes": [
        {"node_id":"safe_step","kind":"condition","depends_on":[],"config":{"left":1,"operator":"eq","right":1}},
        {"node_id":"finish","kind":"terminal","depends_on":["safe_step"],"config":{"outcome":"success"}}
      ]
    }'::jsonb;
    v_effect_definition jsonb := '{
      "schema_version": 1,
      "workflow_key": "recovery.test",
      "version": 3,
      "trigger": "manual",
      "nodes": [
        {"node_id":"external_step","kind":"tool.execute","depends_on":[],"config":{"tool_id":"inventory.update"}},
        {"node_id":"finish","kind":"terminal","depends_on":["external_step"],"config":{"outcome":"success"}}
      ]
    }'::jsonb;
    v_safe_version uuid;
    v_safe_run uuid;
    v_safe_claim record;
    v_exhausted_version uuid;
    v_exhausted_run uuid;
    v_exhausted_claim record;
    v_effect_version uuid;
    v_effect_run uuid;
    v_effect_claim record;
    v_report record;
begin
    insert into auth.users(id) values (v_actor);
    insert into public.organizations(id) values (v_org);
    insert into public.organization_members(organization_id, user_id, role, status)
    values (v_org, v_actor, 'owner', 'active');
    insert into public.workflow_registry(
        id, organization_id, workflow_key, display_name, is_enabled, required_roles
    ) values (
        v_registry, v_org, 'recovery.test', 'Recovery test', true,
        array['owner', 'admin']::text[]
    );

    v_safe_version := public.create_workflow_definition_version(
        v_org, v_registry, 1, v_safe_definition, repeat('1', 64), v_actor
    );
    v_safe_run := public.create_workflow_run(
        v_org, v_registry, v_safe_version, 'manual', 'manual:recovery-safe',
        v_actor, repeat('1', 64), repeat('2', 64), repeat('3', 64)
    );
    select * into v_safe_claim from public.claim_workflow_step(
        v_org, v_safe_run, 'safe_step',
        '11111111-aaaa-4111-8111-111111111111', 5
    );
    update public.workflow_step_runs
       set lease_expires_at = now() - interval '1 second'
     where organization_id = v_org and workflow_run_id = v_safe_run
       and node_id = 'safe_step';

    select * into v_report from public.reconcile_expired_workflow_steps(10, 3);
    if v_report.retried_steps <> 1
       or v_report.failed_steps <> 0
       or v_report.quarantined_runs <> 0 then
        raise exception 'WORKFLOW_RECOVERY_SAFE_COUNTS_INVALID';
    end if;
    if not exists (
        select 1 from public.workflow_step_runs
         where organization_id = v_org and workflow_run_id = v_safe_run
           and node_id = 'safe_step' and status = 'pending'
           and lease_token is null and lease_expires_at is null and attempt = 1
    ) or (select status from public.workflow_runs
           where organization_id = v_org and id = v_safe_run) <> 'queued' then
        raise exception 'WORKFLOW_RECOVERY_SAFE_STEP_NOT_REQUEUED';
    end if;
    select * into v_safe_claim from public.claim_workflow_step(
        v_org, v_safe_run, 'safe_step',
        '22222222-aaaa-4222-8222-222222222222', 5
    );
    if v_safe_claim.attempt <> 2 then
        raise exception 'WORKFLOW_RECOVERY_ATTEMPT_NOT_INCREMENTED';
    end if;

    v_exhausted_version := public.create_workflow_definition_version(
        v_org, v_registry, 2, v_exhausted_definition, repeat('4', 64), v_actor
    );
    v_exhausted_run := public.create_workflow_run(
        v_org, v_registry, v_exhausted_version, 'manual', 'manual:recovery-exhausted',
        v_actor, repeat('4', 64), repeat('5', 64), repeat('6', 64)
    );
    select * into v_exhausted_claim from public.claim_workflow_step(
        v_org, v_exhausted_run, 'safe_step',
        '44444444-aaaa-4444-8444-444444444444', 5
    );
    update public.workflow_step_runs
       set lease_expires_at = now() - interval '1 second'
     where organization_id = v_org and workflow_run_id = v_exhausted_run
       and node_id = 'safe_step';
    select * into v_report from public.reconcile_expired_workflow_steps(10, 1);
    if v_report.retried_steps <> 0 or v_report.failed_steps <> 1
       or v_report.quarantined_runs <> 0 then
        raise exception 'WORKFLOW_RECOVERY_EXHAUSTED_COUNTS_INVALID';
    end if;
    if (select status from public.workflow_runs
         where organization_id = v_org and id = v_exhausted_run) <> 'failed' then
        raise exception 'WORKFLOW_RECOVERY_EXHAUSTED_RUN_NOT_FAILED';
    end if;

    v_effect_version := public.create_workflow_definition_version(
        v_org, v_registry, 3, v_effect_definition, repeat('7', 64), v_actor
    );
    v_effect_run := public.create_workflow_run(
        v_org, v_registry, v_effect_version, 'manual', 'manual:recovery-effect',
        v_actor, repeat('7', 64), repeat('8', 64), repeat('9', 64)
    );
    select * into v_effect_claim from public.claim_workflow_step(
        v_org, v_effect_run, 'external_step',
        '77777777-aaaa-4777-8777-777777777777', 5
    );
    update public.workflow_step_runs
       set lease_expires_at = now() - interval '1 second'
     where organization_id = v_org and workflow_run_id = v_effect_run
       and node_id = 'external_step';
    select * into v_report from public.reconcile_expired_workflow_steps(10, 3);
    if v_report.retried_steps <> 0 or v_report.failed_steps <> 0
       or v_report.quarantined_runs <> 1 then
        raise exception 'WORKFLOW_RECOVERY_SIDE_EFFECT_COUNTS_INVALID';
    end if;
    if (select status from public.workflow_runs
         where organization_id = v_org and id = v_effect_run) <> 'unknown_outcome'
       or not exists (
           select 1 from public.workflow_step_runs
            where organization_id = v_org and workflow_run_id = v_effect_run
              and node_id = 'external_step' and status = 'unknown_outcome'
              and lease_token is null and lease_expires_at is null
       ) then
        raise exception 'WORKFLOW_RECOVERY_SIDE_EFFECT_NOT_QUARANTINED';
    end if;
    if not exists (
        select 1 from public.audit_events
         where organization_id = v_org
           and event_type = 'workflow.run.unknown_outcome'
           and target_id = v_effect_run::text
    ) then
        raise exception 'WORKFLOW_RECOVERY_AUDIT_MISSING';
    end if;

    if has_function_privilege(
        'authenticated',
        'public.reconcile_expired_workflow_steps(integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'WORKFLOW_RECOVERY_AUTHENTICATED_GRANT_PRESENT';
    end if;
end;
$$;

rollback;
