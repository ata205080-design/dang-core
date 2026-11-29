-- Use wall-clock time for idempotency lease fencing after row contention.
-- Preserve accepted/uncertain quarantine: expired reservations are never re-dispatched.
-- Source-only migration. Do not apply without baseline recovery and explicit approval.
begin;

do $preflight$
begin
    if to_regclass('public.execution_idempotency') is null
       or to_regprocedure('public.reserve_execution_idempotency(uuid,text,text,text)') is null
       or to_regprocedure('public.renew_execution_idempotency_lease(uuid,text,text,uuid,integer)') is null
       or to_regprocedure('public.mark_execution_idempotency_accepted(uuid,text,text,uuid,jsonb)') is null
       or to_regprocedure('public.complete_execution_idempotency(uuid,text,text,uuid,text,jsonb)') is null then
        raise exception 'Idempotency fencing prerequisites are missing; recover and verify the canonical baseline and preceding migrations first';
    end if;
end;
$preflight$;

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

    select *
      into v_row
      from public.execution_idempotency
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
     for update;

    if not found then
        return jsonb_build_object('outcome', 'in_progress');
    end if;

    if v_row.payload_fingerprint <> p_payload_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    if v_row.status in ('succeeded', 'failed') then
        return jsonb_build_object('outcome', 'replayed', 'response', v_row.response);
    end if;

    if v_row.status = 'accepted' then
        return jsonb_build_object('outcome', 'in_progress', 'response', v_row.response);
    end if;

    -- Evaluate expiry only after SELECT FOR UPDATE has acquired the row lock.
    if v_row.lease_expires_at <= clock_timestamp() then
        update public.execution_idempotency
           set status = 'accepted',
               response = jsonb_build_object(
                   'status', 'accepted',
                   'error_code', 'IDEMPOTENCY_LEASE_EXPIRED_UNCERTAIN',
                   'message', 'The previous worker lease expired; the external outcome must be reconciled before any retry'
               ),
               updated_at = clock_timestamp()
         where id = v_row.id
           and status = 'reserved'
           and lease_expires_at <= clock_timestamp()
        returning * into v_row;

        if found then
            return jsonb_build_object(
                'outcome', 'in_progress',
                'response', v_row.response
            );
        end if;

        -- Any concurrent state change is treated as in progress, never acquired.
        return jsonb_build_object('outcome', 'in_progress');
    end if;

    return jsonb_build_object('outcome', 'in_progress');
end;
$$;

create or replace function public.renew_execution_idempotency_lease(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_lease_token uuid,
    p_lease_seconds integer default 120
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_lease_seconds < 15 or p_lease_seconds > 300 then
        raise exception 'Invalid idempotency lease duration';
    end if;

    update public.execution_idempotency
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
       and payload_fingerprint = p_payload_fingerprint
       and lease_token = p_lease_token
       and status = 'reserved'
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.mark_execution_idempotency_accepted(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_lease_token uuid,
    p_response jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_response is null
       or jsonb_typeof(p_response) <> 'object'
       or p_response->>'status' <> 'accepted'
       or pg_column_size(p_response) > 65536 then
        raise exception 'Invalid accepted execution response';
    end if;

    update public.execution_idempotency
       set status = 'accepted',
           response = p_response,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
       and payload_fingerprint = p_payload_fingerprint
       and lease_token = p_lease_token
       and status = 'reserved'
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.complete_execution_idempotency(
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
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
       and payload_fingerprint = p_payload_fingerprint
       and lease_token = p_lease_token
       and status = 'reserved'
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

revoke all on function public.reserve_execution_idempotency(uuid, text, text, text)
    from public, anon, authenticated;
grant execute on function public.reserve_execution_idempotency(uuid, text, text, text)
    to service_role;
revoke all on function public.renew_execution_idempotency_lease(uuid, text, text, uuid, integer)
    from public, anon, authenticated;
grant execute on function public.renew_execution_idempotency_lease(uuid, text, text, uuid, integer)
    to service_role;
revoke all on function public.mark_execution_idempotency_accepted(uuid, text, text, uuid, jsonb)
    from public, anon, authenticated;
grant execute on function public.mark_execution_idempotency_accepted(uuid, text, text, uuid, jsonb)
    to service_role;
revoke all on function public.complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)
    from public, anon, authenticated;
grant execute on function public.complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)
    to service_role;

commit;
