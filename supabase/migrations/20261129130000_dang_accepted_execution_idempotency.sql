-- Persist accepted asynchronous executions so expired reservations are never replayed blindly.
-- An accepted external side effect is non-terminal and requires observation/reconciliation.
-- Source-only: do not apply without explicit approval and staging validation.
begin;

do $preflight$
begin
    if to_regclass('public.execution_idempotency') is null then
        raise exception
            'Phase48 blocked: public.execution_idempotency is absent; recover and verify its canonical source migration first';
    end if;

    if not exists (
        select 1
        from information_schema.columns
        where table_schema = 'public'
          and table_name = 'execution_idempotency'
          and column_name in (
              'id', 'organization_id', 'idempotency_key', 'request_id',
              'payload_fingerprint', 'lease_token', 'lease_expires_at',
              'status', 'response', 'updated_at'
          )
        group by table_schema, table_name
        having count(*) = 10
    ) then
        raise exception
            'Phase48 blocked: execution_idempotency schema does not match the reviewed contract';
    end if;

    if not exists (
        select 1
        from pg_constraint
        where conrelid = 'public.execution_idempotency'::regclass
          and conname = 'execution_idempotency_response_consistency'
    ) then
        raise exception
            'Phase48 blocked: expected response consistency constraint is absent';
    end if;

    if not exists (
        select 1
        from pg_constraint
        where conrelid = 'public.execution_idempotency'::regclass
          and conname = 'execution_idempotency_status_check'
    ) then
        raise exception
            'Phase48 blocked: expected idempotency status constraint is absent';
    end if;
end;
$preflight$;

alter table public.execution_idempotency
    drop constraint execution_idempotency_response_consistency;

alter table public.execution_idempotency
    add constraint execution_idempotency_response_consistency
    check (
        (status = 'reserved' and response is null)
        or (status in ('accepted', 'succeeded', 'failed') and response is not null)
    );

alter table public.execution_idempotency
    drop constraint execution_idempotency_status_check;

alter table public.execution_idempotency
    add constraint execution_idempotency_status_check
    check (status in ('reserved', 'accepted', 'succeeded', 'failed'));

create index execution_idempotency_accepted_idx
    on public.execution_idempotency (organization_id, updated_at)
    where status = 'accepted';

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

    if v_row.status = 'accepted' then
        return jsonb_build_object('outcome', 'in_progress', 'response', v_row.response);
    end if;

    if v_row.lease_expires_at <= now() then
        -- An expired reservation may belong to a worker whose external side
        -- effect is still running. Never hand this key to another executor
        -- automatically: quarantine it as accepted/uncertain for reconciliation.
        update public.execution_idempotency
           set status = 'accepted',
               response = jsonb_build_object(
                   'status', 'accepted',
                   'error_code', 'IDEMPOTENCY_LEASE_EXPIRED_UNCERTAIN',
                   'message', 'The previous worker lease expired; the external outcome must be reconciled before any retry'
               ),
               updated_at = now()
         where id = v_row.id
           and status = 'reserved'
           and lease_expires_at <= now()
        returning * into v_row;

        if found then
            return jsonb_build_object(
                'outcome', 'in_progress',
                'response', v_row.response
            );
        end if;

        -- Defensive fallback: do not acquire if the row changed concurrently.
        return jsonb_build_object('outcome', 'in_progress');
    end if;

    return jsonb_build_object('outcome', 'in_progress');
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
           updated_at = now()
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
       and payload_fingerprint = p_payload_fingerprint
       and lease_token = p_lease_token
       and status = 'reserved'
       and lease_expires_at > now();

    return found;
end;
$$;

revoke all on function public.reserve_execution_idempotency(uuid, text, text, text)
    from public, anon, authenticated;
grant execute on function public.reserve_execution_idempotency(uuid, text, text, text)
    to service_role;
revoke all on function public.mark_execution_idempotency_accepted(uuid, text, text, uuid, jsonb)
    from public, anon, authenticated;
grant execute on function public.mark_execution_idempotency_accepted(uuid, text, text, uuid, jsonb)
    to service_role;

commit;
