-- Fence stale workers after an idempotency lease is reclaimed.
-- Source-only migration: do not apply without explicit deployment approval.
begin;

alter table public.execution_idempotency
    add column lease_token uuid not null default gen_random_uuid();

create or replace function public.reserve_execution_idempotency(
    p_organization_id uuid,
    p_idempotency_key text,
    p_request_id text,
    p_payload_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_row public.execution_idempotency%rowtype;
begin
    insert into public.execution_idempotency (
        organization_id, idempotency_key, request_id, payload_fingerprint
    ) values (
        p_organization_id, p_idempotency_key, p_request_id, p_payload_fingerprint
    )
    on conflict (organization_id, idempotency_key) do nothing
    returning * into v_row;

    if found then
        return jsonb_build_object(
            'outcome', 'acquired', 'record_id', v_row.id, 'lease_token', v_row.lease_token
        );
    end if;

    select * into v_row
    from public.execution_idempotency
    where organization_id = p_organization_id
      and idempotency_key = p_idempotency_key
    for update;

    if v_row.payload_fingerprint <> p_payload_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    if v_row.status in ('succeeded', 'failed') then
        return jsonb_build_object('outcome', 'replayed', 'response', v_row.response);
    end if;

    if v_row.lease_expires_at <= now() then
        update public.execution_idempotency
        set lease_expires_at = now() + interval '2 minutes',
            lease_token = gen_random_uuid(),
            request_id = p_request_id,
            updated_at = now()
        where id = v_row.id
        returning * into v_row;
        return jsonb_build_object(
            'outcome', 'acquired', 'record_id', v_row.id, 'lease_token', v_row.lease_token
        );
    end if;

    return jsonb_build_object('outcome', 'in_progress');
end;
$$;

drop function public.complete_execution_idempotency(uuid, text, text, text, jsonb);

create function public.complete_execution_idempotency(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_lease_token uuid,
    p_status text,
    p_response jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status not in ('succeeded', 'failed') or p_response is null then
        raise exception 'Invalid terminal execution state';
    end if;

    update public.execution_idempotency
    set status = p_status,
        response = p_response,
        updated_at = now()
    where organization_id = p_organization_id
      and idempotency_key = p_idempotency_key
      and payload_fingerprint = p_payload_fingerprint
      and lease_token = p_lease_token
      and status = 'reserved';

    return found;
end;
$$;

revoke all on function public.reserve_execution_idempotency(uuid, text, text, text)
    from public, anon, authenticated;
grant execute on function public.reserve_execution_idempotency(uuid, text, text, text)
    to service_role;
revoke all on function public.complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)
    from public, anon, authenticated;
grant execute on function public.complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)
    to service_role;

commit;
