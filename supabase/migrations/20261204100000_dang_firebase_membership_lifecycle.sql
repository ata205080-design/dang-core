-- Phase 243: trusted Firebase membership provisioning and lifecycle RPCs.
-- Additive only. Apply to disposable PostgreSQL first; never apply to canonical DB
-- until the authoritative clean-install baseline and migration chain are approved.

begin;

alter table public.organization_members
    drop constraint if exists organization_members_status_check;
alter table public.organization_members
    add constraint organization_members_status_check
    check (status = any (array['active'::text, 'suspended'::text, 'revoked'::text]));

create table public.firebase_membership_events (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    actor_firebase_uid text not null
        check (char_length(actor_firebase_uid) between 1 and 128
               and actor_firebase_uid = btrim(actor_firebase_uid)
               and actor_firebase_uid !~ '[[:cntrl:]]'),
    target_firebase_uid text not null
        check (char_length(target_firebase_uid) between 1 and 128
               and target_firebase_uid = btrim(target_firebase_uid)
               and target_firebase_uid !~ '[[:cntrl:]]'),
    action text not null check (action in ('provisioned', 'suspended', 'reactivated', 'revoked')),
    previous_status text,
    new_status text not null check (new_status in ('active', 'suspended', 'revoked')),
    assigned_role text not null
        check (assigned_role = any (array['admin'::text, 'manager'::text, 'operator'::text, 'viewer'::text])),
    created_at timestamptz not null default now()
);

alter table public.firebase_membership_events enable row level security;
revoke all on public.firebase_membership_events from public, anon, authenticated, service_role;

create index firebase_membership_events_org_created_idx
    on public.firebase_membership_events (organization_id, created_at desc);

create or replace function public.provision_firebase_org_member(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_target_firebase_uid text,
    p_role text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_actor_role text;
    v_member_id uuid;
    v_existing_role text;
    v_existing_status text;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_actor_firebase_uid is null or p_actor_firebase_uid = btrim('')
       or char_length(p_actor_firebase_uid) > 128
       or p_actor_firebase_uid <> btrim(p_actor_firebase_uid)
       or p_actor_firebase_uid ~ '[[:cntrl:]]'
       or p_target_firebase_uid is null or p_target_firebase_uid = btrim('')
       or char_length(p_target_firebase_uid) > 128
       or p_target_firebase_uid <> btrim(p_target_firebase_uid)
       or p_target_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null
       or p_role not in ('admin', 'manager', 'operator', 'viewer') then
        raise exception 'Invalid Firebase membership provisioning input'
            using errcode = '22023';
    end if;

    -- Serialize membership administration per organization, including last-owner checks.
    perform 1 from public.organizations
     where id = p_organization_id and status = 'active'
     for update;
    if not found then
        raise exception 'Active organization not found' using errcode = 'P0002';
    end if;

    select m.role into v_actor_role
      from public.organization_members m
     where m.organization_id = p_organization_id
       and m.firebase_uid = p_actor_firebase_uid
       and m.status = 'active'
     for update;
    if v_actor_role is null then
        raise exception 'Active owner or admin membership is required'
            using errcode = '42501';
    end if;
    if v_actor_role not in ('owner', 'admin') then
        raise exception 'Owner or admin role is required' using errcode = '42501';
    end if;
    if v_actor_role = 'admin' and p_role = 'admin' then
        raise exception 'Admins cannot provision another admin' using errcode = '42501';
    end if;
    if p_actor_firebase_uid = p_target_firebase_uid then
        raise exception 'Self-provisioning is not permitted' using errcode = '22023';
    end if;

    insert into public.firebase_users(firebase_uid)
    values (p_target_firebase_uid)
    on conflict (firebase_uid) do nothing;

    select id, role, status
      into v_member_id, v_existing_role, v_existing_status
      from public.organization_members
     where organization_id = p_organization_id
       and firebase_uid = p_target_firebase_uid
     for update;

    if v_member_id is not null then
        if v_existing_role = p_role and v_existing_status = 'active' then
            return v_member_id;
        end if;
        raise exception 'Firebase membership already exists; use lifecycle operation'
            using errcode = '23505';
    end if;

    insert into public.organization_members (
        organization_id, user_id, firebase_uid, role, status
    ) values (
        p_organization_id, null, p_target_firebase_uid, p_role, 'active'
    )
    returning id into v_member_id;

    insert into public.firebase_membership_events (
        organization_id, actor_firebase_uid, target_firebase_uid,
        action, previous_status, new_status, assigned_role
    ) values (
        p_organization_id, p_actor_firebase_uid, p_target_firebase_uid,
        'provisioned', null, 'active', p_role
    );

    return v_member_id;
end;
$function$;

create or replace function public.set_firebase_org_member_status(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_target_firebase_uid text,
    p_new_status text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_actor_role text;
    v_member_id uuid;
    v_target_role text;
    v_old_status text;
    v_action text;
    v_active_owner_count bigint;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_actor_firebase_uid is null or p_actor_firebase_uid = btrim('')
       or char_length(p_actor_firebase_uid) > 128
       or p_actor_firebase_uid <> btrim(p_actor_firebase_uid)
       or p_actor_firebase_uid ~ '[[:cntrl:]]'
       or p_target_firebase_uid is null or p_target_firebase_uid = btrim('')
       or char_length(p_target_firebase_uid) > 128
       or p_target_firebase_uid > repeat('z', 128)
       or p_target_firebase_uid <> btrim(p_target_firebase_uid)
       or p_target_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null
       or p_new_status not in ('active', 'suspended', 'revoked') then
        raise exception 'Invalid Firebase membership lifecycle input'
            using errcode = '22023';
    end if;

    perform 1 from public.organizations
     where id = p_organization_id and status = 'active'
     for update;
    if not found then
        raise exception 'Active organization not found' using errcode = 'P0002';
    end if;

    select m.role into v_actor_role
      from public.organization_members m
     where m.organization_id = p_organization_id
       and m.firebase_uid = p_actor_firebase_uid
       and m.status = 'active'
     for update;
    if v_actor_role is null or v_actor_role not in ('owner', 'admin') then
        raise exception 'Active owner or admin membership is required'
            using errcode = '42501';
    end if;

    select id, role, status
      into v_member_id, v_target_role, v_old_status
      from public.organization_members
     where organization_id = p_organization_id
       and firebase_uid = p_target_firebase_uid
     for update;
    if v_member_id is null then
        raise exception 'Firebase membership not found' using errcode = 'P0002';
    end if;
    if v_actor_role = 'admin' and v_target_role in ('owner', 'admin') then
        raise exception 'Admins cannot change owner or admin membership'
            using errcode = '42501';
    end if;
    if v_target_role = 'owner' and p_new_status <> 'active' then
        select count(*) into v_active_owner_count
          from public.organization_members
         where organization_id = p_organization_id
           and role = 'owner'
           and status = 'active';
        if v_active_owner_count <= 1 then
            raise exception 'The last active owner cannot be suspended or revoked'
                using errcode = '23514';
        end if;
    end if;
    if v_old_status = 'revoked' and p_new_status <> 'revoked' then
        raise exception 'Revoked membership is terminal; provision a new identity'
            using errcode = '23514';
    end if;
    if v_old_status = p_new_status then
        return v_member_id;
    end if;

    v_action := case
        when p_new_status = 'suspended' then 'suspended'
        when p_new_status = 'revoked' then 'revoked'
        else 'reactivated'
    end;

    update public.organization_members
       set status = p_new_status
     where id = v_member_id;

    insert into public.firebase_membership_events (
        organization_id, actor_firebase_uid, target_firebase_uid,
        action, previous_status, new_status, assigned_role
    ) values (
        p_organization_id, p_actor_firebase_uid, p_target_firebase_uid,
        v_action, v_old_status, p_new_status,
        case when v_target_role = 'owner' then 'admin' else v_target_role end
    );

    return v_member_id;
end;
$function$;

revoke all on function public.provision_firebase_org_member(text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.set_firebase_org_member_status(text, uuid, text, text)
    from public, anon, authenticated, service_role;
grant execute on function public.provision_firebase_org_member(text, uuid, text, text)
    to service_role;
grant execute on function public.set_firebase_org_member_status(text, uuid, text, text)
    to service_role;

comment on function public.provision_firebase_org_member(text, uuid, text, text) is
    'Service-only Firebase member provisioning. Caller UID must come from verified Firebase token; actor role is revalidated in the transaction.';
comment on function public.set_firebase_org_member_status(text, uuid, text, text) is
    'Service-only Firebase member suspend/reactivate/revoke. Revocation is terminal and last active owner is protected.';

commit;
