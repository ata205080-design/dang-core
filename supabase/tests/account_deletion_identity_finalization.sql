begin;

insert into auth.users (id) values
    ('11111111-1111-4111-8111-111111111111'),
    ('22222222-2222-4222-8222-222222222222'),
    ('33333333-3333-4333-8333-333333333333'),
    ('44444444-4444-4444-8444-444444444444')
on conflict (id) do nothing;

insert into public.organizations (id, created_by)
values ('11111111-aaaa-4aaa-8aaa-111111111111', '44444444-4444-4444-8444-444444444444');

insert into public.account_deletion_requests (user_id, status, requested_at, processed_at)
values
    ('11111111-1111-4111-8111-111111111111', 'requested', now(), null),
    ('22222222-2222-4222-8222-222222222222', 'requested', now(), null),
    ('33333333-3333-4333-8333-333333333333', 'requested', now(), null);

insert into public.account_deletion_audit_scopes (request_id, organization_id)
select id, '11111111-aaaa-4aaa-8aaa-111111111111'
  from public.account_deletion_requests
 where user_id in ('11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222');

create function public.test_fail_privacy_completion_audit()
returns trigger language plpgsql as $trigger$
begin
    if new.event_type = 'privacy.deletion.completed'
       and current_setting('test.fail_privacy_completion_audit', true) = 'on' then
        raise exception 'intentional privacy completion audit failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_privacy_completion_audit
    before insert on public.audit_events
    for each row execute function public.test_fail_privacy_completion_audit();

set local role service_role;
do $finalization_recovery$
declare
    first_job record;
    second_job record;
    third_job record;
    started boolean;
    completed boolean;
    recovered integer;
    retried boolean;
begin
    -- First identity: complete normally after the Auth identity disappears.
    select * into first_job from public.claim_account_deletion_request();
    if first_job.request_id is null then raise exception 'Expected first deletion claim'; end if;
    started := public.begin_account_deletion_finalization(first_job.request_id, first_job.lease_token);
    if started is not true then raise exception 'Finalization marker was not recorded'; end if;
    if public.complete_account_deletion_finalization(first_job.request_id, first_job.lease_token) is true then
        raise exception 'Completion must not occur while Auth identity still exists';
    end if;
    -- Supabase Auth Admin performs this identity delete; service_role must not have direct DELETE on auth.users.
    reset role;
    delete from auth.users where id = first_job.user_id;
    set local role service_role;
    begin
        perform set_config('test.fail_privacy_completion_audit', 'on', true);
        perform public.complete_account_deletion_finalization(first_job.request_id, first_job.lease_token);
        raise exception 'expected transactional privacy completion audit failure';
    exception when others then
        if sqlerrm <> 'intentional privacy completion audit failure' then
            raise exception 'unexpected privacy completion audit failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_privacy_completion_audit', 'off', true);
    if (select status from public.account_deletion_requests where id = first_job.request_id) <> 'processing' then
        raise exception 'deletion completion survived failed audit append';
    end if;
    completed := public.complete_account_deletion_finalization(first_job.request_id, first_job.lease_token);
    if completed is not true then raise exception 'Normal finalization did not complete'; end if;

    -- Second identity: simulate process death after Auth deletion but before completion RPC.
    select * into second_job from public.claim_account_deletion_request();
    if second_job.request_id is null then raise exception 'Expected second deletion claim'; end if;
    started := public.begin_account_deletion_finalization(second_job.request_id, second_job.lease_token);
    if started is not true then raise exception 'Second finalization marker was not recorded'; end if;
    -- Simulate the Auth Admin API committing before the worker crashes.
    reset role;
    delete from auth.users where id = second_job.user_id;
    set local role service_role;
    retried := public.retry_account_deletion_request(second_job.request_id, second_job.lease_token, 'NETWORK_TIMEOUT', true);
    if retried is not false then raise exception 'Deleted identity must not be re-queued'; end if;
    recovered := public.recover_account_deletion_finalization();
    if recovered <> 1 then raise exception 'Expected exactly one crash-recovered deletion, got %', recovered; end if;
    if exists (select 1 from public.account_deletion_requests where id = second_job.request_id and status <> 'completed') then
        raise exception 'Crash-recovered request is not completed';
    end if;
    if (select count(*) from public.audit_events
         where organization_id = '11111111-aaaa-4aaa-8aaa-111111111111'
           and event_type = 'privacy.deletion.completed'
           and outcome = 'success') <> 2 then
        raise exception 'Normal and recovered account deletions were not both audited';
    end if;

    -- Third identity: an Auth deletion without the marker must never auto-complete.
    select * into third_job from public.claim_account_deletion_request();
    if third_job.request_id is null then raise exception 'Expected third deletion claim'; end if;
    -- Simulate an external identity removal without the worker's finalization marker.
    reset role;
    delete from auth.users where id = third_job.user_id;
    set local role service_role;
    recovered := public.recover_account_deletion_finalization();
    if recovered <> 0 then raise exception 'Unmarked Auth deletion must not be auto-completed'; end if;
    if not exists (select 1 from public.account_deletion_requests where id = third_job.request_id and status = 'processing' and user_id is null) then
        raise exception 'Unmarked identity removal must remain visible for manual reconciliation';
    end if;
end;
$finalization_recovery$;

reset role;
drop trigger test_fail_privacy_completion_audit on public.audit_events;
rollback;
