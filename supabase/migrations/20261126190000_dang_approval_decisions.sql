-- Atomic approval decision endpoint.
-- Caller identity comes exclusively from the verified Supabase JWT (auth.uid()).
-- This migration is source-only until explicitly approved and applied.

begin;

create or replace function public.decide_approval_request(
    p_approval_id uuid,
    p_decision text,
    p_reason text default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_actor_id uuid := auth.uid();
    v_approval public.approval_requests%rowtype;
    v_now timestamptz := now();
begin
    if v_actor_id is null then
        raise exception 'Authentication required' using errcode = '28000';
    end if;

    if p_decision not in ('approved', 'rejected') then
        raise exception 'Invalid approval decision' using errcode = '22023';
    end if;

    if p_reason is not null and length(p_reason) > 1000 then
        raise exception 'Decision reason is too long' using errcode = '22023';
    end if;

    select *
      into v_approval
      from public.approval_requests
     where id = p_approval_id
     for update;

    if not found then
        raise exception 'Approval request not found' using errcode = 'P0002';
    end if;

    if not private.has_org_role(
        v_approval.organization_id,
        array['owner', 'admin', 'manager']::text[]
    ) then
        raise exception 'Insufficient organization role' using errcode = '42501';
    end if;

    if v_actor_id = v_approval.requester_id then
        raise exception 'Requester cannot approve their own action' using errcode = '42501';
    end if;

    if v_approval.status <> 'pending' then
        raise exception 'Approval request is no longer pending' using errcode = '40001';
    end if;

    if v_approval.expires_at <= v_now then
        update public.approval_requests
           set status = 'expired',
               updated_at = v_now
         where id = p_approval_id;

        return jsonb_build_object(
            'outcome', 'expired',
            'approval_id', p_approval_id
        );
    end if;

    update public.approval_requests
       set status = p_decision,
           approver_id = v_actor_id,
           decided_at = v_now,
           decision_reason = nullif(btrim(p_reason), ''),
           updated_at = v_now
     where id = p_approval_id;

    return jsonb_build_object(
        'outcome', p_decision,
        'approval_id', p_approval_id,
        'decided_at', v_now
    );
end;
$$;

revoke all on function public.decide_approval_request(uuid, text, text)
    from public, anon, service_role;
grant execute on function public.decide_approval_request(uuid, text, text)
    to authenticated;

commit;
