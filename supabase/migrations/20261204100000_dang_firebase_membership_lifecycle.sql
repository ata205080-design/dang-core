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
    target_firebase_uid text
        check (target_firebase_uid is null or (
               char_length(target_firebase_uid) between 1 and 128
               and target_firebase_uid = btrim(target_firebase_uid)
               and target_firebase_uid !~ '[[:cntrl:]]')),
    action text not null check (action in ('provisioned', 'suspended', 'reactivated', 'revoked')),
    previous_status text,
    new_status text not null check (new_status in ('active', 'suspended', 'revoked')),
    assigned_role text not null
        check (assigned_role = any (array['owner'::text, 'admin'::text, 'manager'::text, 'operator'::text, 'viewer'::text])),
    created_at timestamptz not null default now()
);

alter table public.firebase_membership_events enable row level security;
revoke all on public.firebase_membership_events from public, anon, authenticated, service_role;

create index firebase_membership_events_org_created_idx
    on public.firebase_membership_events (organization_id, created_at desc);


alter table public.firebase_membership_events
    drop constraint if exists firebase_membership_events_action_check;
alter table public.firebase_membership_events
    add constraint firebase_membership_events_action_check
    check (action in ('provisioned', 'invited', 'invite_revoked', 'suspended', 'reactivated', 'revoked'));

create table public.firebase_membership_invites (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    created_by_firebase_uid text not null
        check (char_length(created_by_firebase_uid) between 1 and 128
               and created_by_firebase_uid = btrim(created_by_firebase_uid)
               and created_by_firebase_uid !~ '[[:cntrl:]]'),
    role text not null
        check (role = any (array['admin'::text, 'manager'::text, 'operator'::text, 'viewer'::text])),
    token_hash text not null unique
        check (token_hash ~ '^[0-9a-f]{64}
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
       or p_role is null or p_role not in ('admin', 'manager', 'operator', 'viewer') then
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
       or p_target_firebase_uid <> btrim(p_target_firebase_uid)
       or p_target_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null
       or p_new_status is null or p_new_status not in ('active', 'suspended', 'revoked') then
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
        v_target_role
    );

    return v_member_id;
end;
$function$;


create or replace function public.create_firebase_org_invite(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_token_hash text,
    p_role text,
    p_expires_at timestamptz
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_actor_role text;
    v_invite_id uuid;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_actor_firebase_uid is null or p_actor_firebase_uid = ''
       or char_length(p_actor_firebase_uid) > 128
       or p_actor_firebase_uid <> btrim(p_actor_firebase_uid)
       or p_actor_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null
       or p_token_hash is null or p_token_hash !~ '^[0-9a-f]{64}text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.set_firebase_org_member_status(text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.create_firebase_org_invite(text, uuid, text, text, timestamptz)
    from public, anon, authenticated, service_role;
revoke all on function public.accept_firebase_org_invite(text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.revoke_firebase_org_invite(text, uuid, uuid)
    from public, anon, authenticated, service_role;
grant execute on function public.provision_firebase_org_member(text, uuid, text, text)
    to service_role;
grant execute on function public.set_firebase_org_member_status(text, uuid, text, text)
    to service_role;
grant execute on function public.create_firebase_org_invite(text, uuid, text, text, timestamptz)
    to service_role;
grant execute on function public.accept_firebase_org_invite(text, text)
    to service_role;
grant execute on function public.revoke_firebase_org_invite(text, uuid, uuid)
    to service_role;

comment on function public.provision_firebase_org_member(text, uuid, text, text) is
    'Service-only Firebase member provisioning. Caller UID must come from verified Firebase token; actor role is revalidated in the transaction.';
comment on function public.set_firebase_org_member_status(text, uuid, text, text) is
    'Service-only Firebase member suspend/reactivate/revoke. Revocation is terminal and last active owner is protected.';
comment on table public.firebase_membership_invites is
    'Single-use, expiring Firebase membership invitations. Only token hashes are persisted; direct table access is denied.';

commit;
),
    expires_at timestamptz not null,
    accepted_by_firebase_uid text,
    accepted_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz not null default now(),
    check ((accepted_at is null) = (accepted_by_firebase_uid is null)),
    check (accepted_at is null or revoked_at is null)
);

alter table public.firebase_membership_invites enable row level security;
revoke all on public.firebase_membership_invites from public, anon, authenticated, service_role;
create index firebase_membership_invites_org_created_idx
    on public.firebase_membership_invites (organization_id, created_at desc);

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
        v_target_role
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

       or p_role is null or p_role not in ('admin', 'manager', 'operator', 'viewer')
       or p_expires_at is null
       or p_expires_at <= now() + interval '15 minutes'
       or p_expires_at > now() + interval '7 days' then
        raise exception 'Invalid Firebase invitation input' using errcode = '22023';
    end if;

    perform 1 from public.organizations
     where id = p_organization_id and status = 'active'
     for update;
    if not found then
        raise exception 'Active organization not found' using errcode = 'P0002';
    end if;

    select role into v_actor_role
      from public.organization_members
     where organization_id = p_organization_id
       and firebase_uid = p_actor_firebase_uid
       and status = 'active'
     for update;
    if v_actor_role is null or v_actor_role not in ('owner', 'admin') then
        raise exception 'Active owner or admin membership is required' using errcode = '42501';
    end if;
    if v_actor_role = 'admin' and p_role = 'admin' then
        raise exception 'Admins cannot invite another admin' using errcode = '42501';
    end if;

    insert into public.firebase_membership_invites (
        organization_id, created_by_firebase_uid, role, token_hash, expires_at
    ) values (
        p_organization_id, p_actor_firebase_uid, p_role, p_token_hash, p_expires_at
    )
    returning id into v_invite_id;
    return v_invite_id;
end;
$function$;

create or replace function public.accept_firebase_org_invite(
    p_token_hash text,
    p_firebase_uid text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_invite public.firebase_membership_invites%rowtype;
    v_creator_role text;
    v_member_id uuid;
    v_member_status text;
    v_organization_id uuid;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_token_hash is null or p_token_hash !~ '^[0-9a-f]{64}text, uuid, text, text)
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
),
    expires_at timestamptz not null,
    accepted_by_firebase_uid text,
    accepted_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz not null default now(),
    check ((accepted_at is null) = (accepted_by_firebase_uid is null)),
    check (accepted_at is null or revoked_at is null)
);

alter table public.firebase_membership_invites enable row level security;
revoke all on public.firebase_membership_invites from public, anon, authenticated, service_role;
create index firebase_membership_invites_org_created_idx
    on public.firebase_membership_invites (organization_id, created_at desc);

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
        v_target_role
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

       or p_firebase_uid is null or p_firebase_uid = ''
       or char_length(p_firebase_uid) > 128
       or p_firebase_uid <> btrim(p_firebase_uid)
       or p_firebase_uid ~ '[[:cntrl:]]' then
        raise exception 'Invalid Firebase invitation acceptance input' using errcode = '22023';
    end if;

    select organization_id into v_organization_id
      from public.firebase_membership_invites
     where token_hash = p_token_hash;
    if not found then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;
    -- Match the organization-before-invite lock order used by create/revoke.
    perform 1 from public.organizations
     where id = v_organization_id and status = 'active'
     for update;
    if not found then
        raise exception 'Active organization not found' using errcode = 'P0002';
    end if;

    select * into v_invite
      from public.firebase_membership_invites
     where token_hash = p_token_hash
     for update;
    if not found or v_invite.organization_id <> v_organization_id then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;

    if v_invite.accepted_at is not null then
        if v_invite.accepted_by_firebase_uid = p_firebase_uid then
            select id, status into v_member_id, v_member_status
              from public.organization_members
             where organization_id = v_invite.organization_id
               and firebase_uid = p_firebase_uid;
            if v_member_id is not null and v_member_status = 'active' then
                return v_member_id;
            end if;
            raise exception 'Invitation was already accepted; membership is not active'
                using errcode = '23514';
        end if;
        raise exception 'Invitation has already been consumed' using errcode = '23505';
    end if;
    if v_invite.revoked_at is not null or v_invite.expires_at <= now() then
        raise exception 'Invitation is expired or revoked' using errcode = '23514';
    end if;

    select role into v_creator_role
      from public.organization_members
     where organization_id = v_invite.organization_id
       and firebase_uid = v_invite.created_by_firebase_uid
       and status = 'active'
     for update;
    if v_creator_role is null or v_creator_role not in ('owner', 'admin')
       or (v_creator_role = 'admin' and v_invite.role = 'admin') then
        raise exception 'Invitation creator is no longer authorized'
            using errcode = '42501';
    end if;

    if exists (
        select 1 from public.organization_members
         where organization_id = v_invite.organization_id
           and firebase_uid = p_firebase_uid
    ) then
        raise exception 'Firebase identity already has an organization membership'
            using errcode = '23505';
    end if;

    insert into public.firebase_users(firebase_uid)
    values (p_firebase_uid)
    on conflict (firebase_uid) do nothing;

    insert into public.organization_members (
        organization_id, user_id, firebase_uid, role, status
    ) values (
        v_invite.organization_id, null, p_firebase_uid, v_invite.role, 'active'
    )
    returning id into v_member_id;

    update public.firebase_membership_invites
       set accepted_by_firebase_uid = p_firebase_uid,
           accepted_at = now()
     where id = v_invite.id;

    insert into public.firebase_membership_events (
        organization_id, actor_firebase_uid, target_firebase_uid,
        action, previous_status, new_status, assigned_role
    ) values (
        v_invite.organization_id, v_invite.created_by_firebase_uid, p_firebase_uid,
        'invited', null, 'active', v_invite.role
    );

    return v_member_id;
end;
$function$;

create or replace function public.revoke_firebase_org_invite(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_invite_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_actor_role text;
    v_invite public.firebase_membership_invites%rowtype;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_actor_firebase_uid is null or p_actor_firebase_uid = ''
       or char_length(p_actor_firebase_uid) > 128
       or p_actor_firebase_uid <> btrim(p_actor_firebase_uid)
       or p_actor_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null or p_invite_id is null then
        raise exception 'Invalid Firebase invitation revocation input'
            using errcode = '22023';
    end if;

    perform 1 from public.organizations
     where id = p_organization_id and status = 'active'
     for update;
    if not found then
        raise exception 'Active organization not found' using errcode = 'P0002';
    end if;
    select role into v_actor_role
      from public.organization_members
     where organization_id = p_organization_id
       and firebase_uid = p_actor_firebase_uid
       and status = 'active'
     for update;
    if v_actor_role is null or v_actor_role not in ('owner', 'admin') then
        raise exception 'Active owner or admin membership is required' using errcode = '42501';
    end if;

    select * into v_invite
      from public.firebase_membership_invites
     where id = p_invite_id and organization_id = p_organization_id
     for update;
    if not found then
        raise exception 'Invitation not found' using errcode = 'P0002';
    end if;
    if v_actor_role = 'admin' and v_invite.role = 'admin' then
        raise exception 'Admins cannot revoke admin invitations' using errcode = '42501';
    end if;
    if v_invite.accepted_at is not null then
        raise exception 'Accepted invitation cannot be revoked' using errcode = '23514';
    end if;
    if v_invite.revoked_at is null then
        update public.firebase_membership_invites
           set revoked_at = now()
         where id = p_invite_id;
        insert into public.firebase_membership_events (
            organization_id, actor_firebase_uid, target_firebase_uid,
            action, previous_status, new_status, assigned_role
        ) values (
            p_organization_id, p_actor_firebase_uid, null,
            'invite_revoked', null, 'revoked', v_invite.role
        );
    end if;
    return true;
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
),
    expires_at timestamptz not null,
    accepted_by_firebase_uid text,
    accepted_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz not null default now(),
    check ((accepted_at is null) = (accepted_by_firebase_uid is null)),
    check (accepted_at is null or revoked_at is null)
);

alter table public.firebase_membership_invites enable row level security;
revoke all on public.firebase_membership_invites from public, anon, authenticated, service_role;
create index firebase_membership_invites_org_created_idx
    on public.firebase_membership_invites (organization_id, created_at desc);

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
        v_target_role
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
