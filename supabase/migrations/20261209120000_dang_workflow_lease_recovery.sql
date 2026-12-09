-- Conservative workflow lease recovery.
-- Pure deterministic nodes may retry within a bounded attempt budget.
-- Agent/tool nodes are never replayed after an expired lease: their outcome is ambiguous.
begin;

create or replace function public.reconcile_expired_workflow_steps(
    p_limit integer default 100,
    p_max_attempts integer default 3
)
returns table (retried_steps integer, failed_steps integer, quarantined_runs integer)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run record;
    v_now timestamptz;
    v_has_ambiguous_side_effect boolean;
    v_retried integer;
    v_failed integer;
    v_quarantined integer := 0;
    v_total_retried integer := 0;
    v_total_failed integer := 0;
begin
    if p_limit is null or p_limit not between 1 and 500
       or p_max_attempts is null or p_max_attempts not between 1 and 10 then
        raise exception 'WORKFLOW_RECOVERY_INPUT_INVALID' using errcode = '22023';
    end if;

    -- Lock the parent run first, matching claim/complete/cancel lock ordering.
    -- A run is eligible only when every currently running step has expired.
    for v_run in
        select r.organization_id, r.id, r.actor_user_id
          from public.workflow_runs r
         where r.status in ('running', 'waiting')
           and exists (
               select 1 from public.workflow_step_runs s
                where s.organization_id = r.organization_id
                  and s.workflow_run_id = r.id
                  and s.status = 'running'
                  and s.lease_expires_at <= clock_timestamp()
           )
           and not exists (
               select 1 from public.workflow_step_runs s
                where s.organization_id = r.organization_id
                  and s.workflow_run_id = r.id
                  and s.status = 'running'
                  and s.lease_expires_at > clock_timestamp()
           )
         order by r.updated_at, r.created_at
         for update of r skip locked
         limit p_limit
    loop
        v_now := clock_timestamp();
        select exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = v_run.organization_id
               and s.workflow_run_id = v_run.id
               and s.status = 'running'
               and s.node_kind in ('agent.run', 'tool.execute')
               and s.lease_expires_at <= v_now
        ) into v_has_ambiguous_side_effect;

        if v_has_ambiguous_side_effect then
            -- One ambiguous side effect quarantines the entire run. Other in-flight
            -- steps are fenced too; none may complete or be replayed after this point.
            update public.workflow_step_runs
               set status = 'unknown_outcome',
                   error_code = 'WORKFLOW_LEASE_EXPIRED_UNKNOWN_OUTCOME',
                   lease_token = null, lease_expires_at = null,
                   resume_at = null, finished_at = v_now, updated_at = v_now
             where organization_id = v_run.organization_id
               and workflow_run_id = v_run.id and status = 'running';

            update public.workflow_step_runs
               set status = 'cancelled', lease_token = null,
                   lease_expires_at = null, resume_at = null,
                   finished_at = v_now, updated_at = v_now
             where organization_id = v_run.organization_id
               and workflow_run_id = v_run.id
               and status in ('pending', 'waiting');

            insert into public.audit_events (
                organization_id, actor_user_id, event_type, target_type,
                target_id, outcome, details
            )
            select s.organization_id, v_run.actor_user_id,
                   'workflow.step.unknown_outcome', 'workflow_step',
                   s.workflow_run_id::text, 'failure',
                   jsonb_build_object(
                       'run_id', s.workflow_run_id::text,
                       'node_id', s.node_id,
                       'error_code', s.error_code,
                       'reason', 'expired_lease_with_possible_side_effect'
                   )
              from public.workflow_step_runs s
             where s.organization_id = v_run.organization_id
               and s.workflow_run_id = v_run.id
               and s.status = 'unknown_outcome'
               and s.updated_at = v_now;

            update public.workflow_runs
               set status = 'unknown_outcome',
                   error_code = 'WORKFLOW_LEASE_EXPIRED_UNKNOWN_OUTCOME',
                   finished_at = v_now, updated_at = v_now
             where organization_id = v_run.organization_id and id = v_run.id;

            insert into public.audit_events (
                organization_id, actor_user_id, event_type, target_type,
                target_id, outcome, details
            ) values (
                v_run.organization_id, v_run.actor_user_id,
                'workflow.run.unknown_outcome', 'workflow_run',
                v_run.id::text, 'failure',
                jsonb_build_object(
                    'run_id', v_run.id::text,
                    'error_code', 'WORKFLOW_LEASE_EXPIRED_UNKNOWN_OUTCOME'
                )
            );
            v_quarantined := v_quarantined + 1;
        else
            select count(*) filter (where s.attempt < p_max_attempts)::integer,
                   count(*) filter (where s.attempt >= p_max_attempts)::integer
              into v_retried, v_failed
              from public.workflow_step_runs s
             where s.organization_id = v_run.organization_id
               and s.workflow_run_id = v_run.id and s.status = 'running';

            update public.workflow_step_runs
               set status = case when attempt < p_max_attempts
                                 then 'pending' else 'failed' end,
                   error_code = case when attempt < p_max_attempts
                                     then null else 'WORKFLOW_RETRY_EXHAUSTED' end,
                   lease_token = null, lease_expires_at = null,
                   finished_at = case when attempt < p_max_attempts
                                      then null else v_now end,
                   updated_at = v_now
             where organization_id = v_run.organization_id
               and workflow_run_id = v_run.id and status = 'running';

            insert into public.audit_events (
                organization_id, actor_user_id, event_type, target_type,
                target_id, outcome, details
            )
            select s.organization_id, v_run.actor_user_id,
                   case when s.status = 'pending'
                        then 'workflow.step.retry_scheduled'
                        else 'workflow.step.failed' end,
                   'workflow_step', s.workflow_run_id::text,
                   case when s.status = 'pending' then 'success' else 'failure' end,
                   jsonb_build_object(
                       'run_id', s.workflow_run_id::text,
                       'node_id', s.node_id,
                       'attempt', s.attempt,
                       'error_code', s.error_code,
                       'reason', 'expired_lease_safe_node'
                   )
              from public.workflow_step_runs s
             where s.organization_id = v_run.organization_id
               and s.workflow_run_id = v_run.id
               and s.updated_at = v_now
               and s.status in ('pending', 'failed')
               and s.node_kind in ('condition', 'transform', 'wait', 'terminal');

            if v_failed > 0 then
                update public.workflow_step_runs
                   set status = 'cancelled', resume_at = null,
                       finished_at = v_now, updated_at = v_now
                 where organization_id = v_run.organization_id
                   and workflow_run_id = v_run.id
                   and status in ('pending', 'waiting');

                update public.workflow_runs
                   set status = 'failed',
                       error_code = 'WORKFLOW_RETRY_EXHAUSTED',
                       finished_at = v_now, updated_at = v_now
                 where organization_id = v_run.organization_id and id = v_run.id;
            else
                update public.workflow_runs
                   set status = case when exists (
                       select 1 from public.workflow_step_runs s
                        where s.organization_id = v_run.organization_id
                          and s.workflow_run_id = v_run.id
                          and s.status = 'waiting'
                   ) then 'waiting' else 'queued' end,
                       error_code = null, finished_at = null, updated_at = v_now
                 where organization_id = v_run.organization_id and id = v_run.id;
            end if;

            v_total_retried := v_total_retried + v_retried;
            v_total_failed := v_total_failed + v_failed;
        end if;
    end loop;

    return query select v_total_retried, v_total_failed, v_quarantined;
end;
$function$;

revoke all on function public.reconcile_expired_workflow_steps(integer, integer)
    from public, anon, authenticated, service_role;
grant execute on function public.reconcile_expired_workflow_steps(integer, integer)
    to service_role;

commit;
