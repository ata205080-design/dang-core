-- Extend the transactional outbox lease while its operation handler is running.
-- Source-only migration. Apply only through an explicitly approved migration process.
begin;

create or replace function public.renew_agent_outbox_lease(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_lease_seconds integer default 60
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox lease renewal request';
    end if;

    update public.agent_outbox
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

revoke all on function public.renew_agent_outbox_lease(uuid, uuid, integer)
    from public, anon, authenticated;
grant execute on function public.renew_agent_outbox_lease(uuid, uuid, integer)
    to service_role;

commit;
