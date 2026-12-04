-- Disposable-database contract tests for the Firebase membership lifecycle RPCs.
-- Requires the clean-install candidate plus the Firebase UID expansion and lifecycle migrations.

begin;

do $firebase_lifecycle$
declare
    v_org uuid;
    v_owner_uid text := 'phase243-owner';
    v_target_uid text := 'phase243-target';
    v_admin_uid text := 'phase243-admin';
    v_member_id uuid;
    v_replayed_id uuid;
    v_count integer;
begin
    insert into auth.users(id)
    values ('a2430000-0000-4000-8000-000000000001')
    on conflict do nothing;

    v_org := 'a2430000-0000-4000-8000-000000000100';
    insert into public.organizations(id, name, slug, status, created_by)
    values (v_org, 'Phase 243 Lifecycle Test', 'phase-243-lifecycle-test', 'active',
            'a2430000-0000-4000-8000-000000000001')
    on conflict (id) do nothing;

    insert into public.firebase_users(firebase_uid)
    values (v_owner_uid), (v_admin_uid)
    on conflict do nothing;

    insert into public.organization_members(
        organization_id, user_id, firebase_uid, role, status
    ) values (
        v_org, null, v_owner_uid, 'owner', 'active'
    );

    perform set_config('request.jwt.claim.role', 'service_role', true);

    v_member_id := public.provision_firebase_org_member(
        v_owner_uid, v_org, v_target_uid, 'operator'
    );
    v_replayed_id := public.provision_firebase_org_member(
        v_owner_uid, v_org, v_target_uid, 'operator'
    );
    if v_member_id is distinct from v_replayed_id then
        raise exception 'Idempotent provisioning returned a different membership ID';
    end if;

    select count(*) into v_count
      from public.firebase_membership_events
     where organization_id = v_org
       and target_firebase_uid = v_target_uid
       and action = 'provisioned';
    if v_count <> 1 then
        raise exception 'Provisioning replay wrote duplicate audit events';
    end if;

    perform public.set_firebase_org_member_status(
        v_owner_uid, v_org, v_target_uid, 'suspended'
    );
    if exists (
        select 1 from public.resolve_firebase_chat_membership(v_target_uid, v_org)
    ) then
        raise exception 'Suspended member remained authorized';
    end if;

    perform public.set_firebase_org_member_status(
        v_owner_uid, v_org, v_target_uid, 'active'
    );
    if not exists (
        select 1 from public.resolve_firebase_chat_membership(v_target_uid, v_org)
    ) then
        raise exception 'Reactivated member was not authorized';
    end if;

    perform public.set_firebase_org_member_status(
        v_owner_uid, v_org, v_target_uid, 'revoked'
    );
    if exists (
        select 1 from public.resolve_firebase_chat_membership(v_target_uid, v_org)
    ) then
        raise exception 'Revoked member remained authorized';
    end if;

    begin
        perform public.set_firebase_org_member_status(
            v_owner_uid, v_org, v_target_uid, 'active'
        );
        raise exception 'Revoked membership was unexpectedly reactivated';
    exception when check_violation then
        null;
    end;

    begin
        perform public.set_firebase_org_member_status(
            v_owner_uid, v_org, v_owner_uid, 'suspended'
        );
        raise exception 'Last active owner was unexpectedly suspended';
    exception when check_violation then
        null;
    end;

    perform public.provision_firebase_org_member(
        v_owner_uid, v_org, v_admin_uid, 'admin'
    );
    begin
        perform public.provision_firebase_org_member(
            v_admin_uid, v_org, 'phase243-admin-created', 'admin'
        );
        raise exception 'Admin provisioned another admin';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform public.provision_firebase_org_member(
            v_target_uid, v_org, 'phase243-escalation', 'manager'
        );
        raise exception 'Non-admin member provisioned another member';
    exception when insufficient_privilege then
        null;
    end;

    select count(*) into v_count
      from public.firebase_membership_events
     where organization_id = v_org
       and target_firebase_uid = v_target_uid
       and action in ('suspended', 'reactivated', 'revoked');
    if v_count <> 3 then
        raise exception 'Lifecycle audit events are missing or duplicated';
    end if;

    if has_function_privilege(
        'anon',
        'public.provision_firebase_org_member(text,uuid,text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.provision_firebase_org_member(text,uuid,text,text)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.provision_firebase_org_member(text,uuid,text,text)',
        'EXECUTE'
    ) then
        raise exception 'Provisioning RPC grants are not service_role-only';
    end if;

    if has_table_privilege('service_role', 'public.firebase_membership_events', 'SELECT')
       or has_table_privilege('service_role', 'public.firebase_membership_events', 'INSERT')
       or has_table_privilege('authenticated', 'public.firebase_membership_events', 'SELECT') then
        raise exception 'Membership audit table must have no direct grants';
    end if;
end
$firebase_lifecycle$;

do $firebase_invites$
declare
    v_org uuid;
    v_invite uuid;
    v_accepted_invite uuid;
    v_member uuid;
    v_replayed uuid;
    v_count integer;
begin
    select id into v_org
      from public.organizations
     where slug = 'phase-243-lifecycle-test';

    v_invite := public.create_firebase_org_invite(
        'phase243-owner', v_org, repeat('a', 64), 'operator', now() + interval '1 day'
    );
    v_accepted_invite := v_invite;
    v_member := public.accept_firebase_org_invite(repeat('a', 64), 'phase243-invitee');
    v_replayed := public.accept_firebase_org_invite(repeat('a', 64), 'phase243-invitee');
    if v_member is distinct from v_replayed then
        raise exception 'Invite acceptance replay did not return the same membership';
    end if;
    if not exists (
        select 1 from public.organization_members
         where id = v_member and organization_id = v_org
           and firebase_uid = 'phase243-invitee'
           and role = 'operator' and status = 'active'
    ) then
        raise exception 'Invite acceptance did not provision the invited role';
    end if;

    begin
        perform public.accept_firebase_org_invite(repeat('a', 64), 'phase243-other-user');
        raise exception 'A consumed invite was accepted by another Firebase UID';
    exception when unique_violation then
        null;
    end;

    v_invite := public.create_firebase_org_invite(
        'phase243-owner', v_org, repeat('b', 64), 'viewer', now() + interval '1 day'
    );
    if not public.revoke_firebase_org_invite('phase243-owner', v_org, v_invite) then
        raise exception 'Invite revocation did not report success';
    end if;
    if not exists (
        select 1 from public.firebase_membership_events
         where invite_id = v_invite and action = 'invite_created'
           and new_status = 'pending'
    ) or not exists (
        select 1 from public.firebase_membership_events
         where invite_id = v_invite and action = 'invite_revoked'
           and previous_status = 'pending' and new_status = 'revoked'
    ) then
        raise exception 'Invitation creation/revocation audit trail is incomplete';
    end if;
    begin
        perform public.accept_firebase_org_invite(repeat('b', 64), 'phase243-revoked-invitee');
        raise exception 'A revoked invitation was accepted';
    exception when check_violation then
        null;
    end;

    v_invite := public.create_firebase_org_invite(
        'phase243-owner', v_org, repeat('c', 64), 'viewer', now() + interval '1 day'
    );
    update public.firebase_membership_invites
       set expires_at = now() - interval '1 minute'
     where id = v_invite;
    begin
        perform public.accept_firebase_org_invite(repeat('c', 64), 'phase243-expired-invitee');
        raise exception 'An expired invitation was accepted';
    exception when check_violation then
        null;
    end;

    begin
        perform public.create_firebase_org_invite(
            'phase243-admin', v_org, repeat('d', 64), 'admin', now() + interval '1 day'
        );
        raise exception 'Admin created an admin invitation';
    exception when insufficient_privilege then
        null;
    end;

    select count(*) into v_count
      from public.firebase_membership_events
     where organization_id = v_org and action = 'invited'
       and target_firebase_uid = 'phase243-invitee';
    if v_count <> 1 then
        raise exception 'Invitation acceptance audit event is missing or duplicated';
    end if;
    if not exists (
        select 1 from public.firebase_membership_events
         where invite_id = v_accepted_invite and action = 'invited'
           and previous_status = 'pending' and new_status = 'active'
    ) then
        raise exception 'Invitation acceptance is not bound to its audit event';
    end if;

    if has_function_privilege(
        'anon', 'public.accept_firebase_org_invite(text,text)', 'EXECUTE'
    ) or has_function_privilege(
        'authenticated', 'public.accept_firebase_org_invite(text,text)', 'EXECUTE'
    ) then
        raise exception 'Untrusted role can execute invite acceptance RPC';
    end if;
end
$firebase_invites$;

do $firebase_identity_link$
declare
    v_org uuid;
    v_supabase_user uuid := 'a2430000-0000-4000-8000-000000000001';
    v_expired_user uuid := 'a2430000-0000-4000-8000-000000000002';
    v_challenge uuid;
    v_linked_count integer;
begin
    select id into v_org
      from public.organizations
     where slug = 'phase-243-lifecycle-test';

    insert into auth.users(id) values (v_expired_user) on conflict do nothing;
    insert into public.organization_members(
        organization_id, user_id, role, status
    ) values (
        v_org, v_supabase_user, 'viewer', 'active'
    );

    v_challenge := public.create_firebase_identity_link_challenge(
        'phase243-linked-firebase-uid',
        v_supabase_user,
        repeat('e', 64),
        now() + interval '5 minutes'
    );
    v_linked_count := public.complete_firebase_identity_link(
        'phase243-linked-firebase-uid', repeat('e', 64)
    );
    if v_linked_count <> 1 then
        raise exception 'Identity link did not preserve and bind the legacy membership';
    end if;
    if not exists (
        select 1 from public.firebase_users
         where firebase_uid = 'phase243-linked-firebase-uid'
           and supabase_user_id = v_supabase_user
    ) then
        raise exception 'Firebase-to-Supabase identity anchor was not persisted';
    end if;
    if public.resolve_firebase_supabase_user_id('phase243-linked-firebase-uid')
       is distinct from v_supabase_user then
        raise exception 'Service-side Firebase identity resolver returned the wrong UUID';
    end if;
    if public.resolve_firebase_supabase_user_id('phase243-expired-link-uid') is not null then
        raise exception 'Unlinked Firebase identity unexpectedly resolved to a Supabase UUID';
    end if;
    if not exists (
        select 1 from public.organization_members
         where organization_id = v_org
           and user_id = v_supabase_user
           and firebase_uid = 'phase243-linked-firebase-uid'
           and role = 'viewer' and status = 'active'
    ) then
        raise exception 'Legacy UUID membership was not preserved during identity linking';
    end if;

    begin
        perform public.complete_firebase_identity_link(
            'phase243-linked-firebase-uid', repeat('e', 64)
        );
        raise exception 'Consumed identity-link challenge was replayed';
    exception when check_violation then
        null;
    end;

    begin
        perform public.create_firebase_identity_link_challenge(
            'phase243-second-firebase-uid',
            v_supabase_user,
            repeat('f', 64),
            now() + interval '5 minutes'
        );
        raise exception 'One Supabase UUID was linked to multiple Firebase UIDs';
    exception when unique_violation then
        null;
    end;

    v_challenge := public.create_firebase_identity_link_challenge(
        'phase243-expired-link-uid',
        v_expired_user,
        repeat('1', 64),
        now() + interval '5 minutes'
    );
    update public.firebase_identity_link_challenges
       set expires_at = now() - interval '1 minute'
     where id = v_challenge;
    begin
        perform public.complete_firebase_identity_link(
            'phase243-expired-link-uid', repeat('1', 64)
        );
        raise exception 'Expired identity-link challenge was accepted';
    exception when check_violation then
        null;
    end;

    perform public.set_firebase_org_member_role(
        'phase243-owner', v_org, 'phase243-linked-firebase-uid', 'admin'
    );
    begin
        perform public.set_firebase_org_member_role(
            'phase243-admin', v_org, 'phase243-linked-firebase-uid', 'viewer'
        );
        raise exception 'Admin changed an admin membership';
    exception when insufficient_privilege then
        null;
    end;
    perform public.set_firebase_org_member_role(
        'phase243-owner', v_org, 'phase243-linked-firebase-uid', 'viewer'
    );
    begin
        perform public.set_firebase_org_member_role(
            'phase243-admin', v_org, 'phase243-linked-firebase-uid', 'admin'
        );
        raise exception 'Admin promoted a member to admin';
    exception when insufficient_privilege then
        null;
    end;
    begin
        perform public.set_firebase_org_member_role(
            'phase243-owner', v_org, 'phase243-owner', 'viewer'
        );
        raise exception 'Last active owner was demoted';
    exception when check_violation then
        null;
    end;

    select count(*) into v_linked_count
      from public.firebase_membership_events
     where organization_id = v_org
       and action = 'role_changed'
       and target_firebase_uid = 'phase243-linked-firebase-uid';
    if v_linked_count <> 2 then
        raise exception 'Role-change audit events are missing or duplicated';
    end if;

    select count(*) into v_linked_count
      from public.firebase_membership_events
     where organization_id = v_org
       and action = 'identity_linked'
       and target_firebase_uid = 'phase243-linked-firebase-uid';
    if v_linked_count <> 1 then
        raise exception 'Identity-link audit event is missing or duplicated';
    end if;

    if has_function_privilege(
        'anon',
        'public.complete_firebase_identity_link(text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.complete_firebase_identity_link(text,text)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.complete_firebase_identity_link(text,text)',
        'EXECUTE'
    ) then
        raise exception 'Identity-link RPC grants are not service_role-only';
    end if;
    if has_function_privilege(
        'anon',
        'public.resolve_firebase_supabase_user_id(text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.resolve_firebase_supabase_user_id(text)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.resolve_firebase_supabase_user_id(text)',
        'EXECUTE'
    ) then
        raise exception 'Linked identity resolver grants are not service_role-only';
    end if;
end
$firebase_identity_link$;


do $firebase_membership_audit$
declare
    v_org uuid := 'a2430000-0000-4000-8000-000000000100';
    v_rows integer;
begin
    perform set_config('request.jwt.claim.role', 'service_role', true);

    select count(*) into v_rows
      from public.list_firebase_membership_events(
          'phase243-owner', v_org, 100, 0
      );
    if v_rows < 5 then
        raise exception 'Owner audit read did not return expected lifecycle events';
    end if;

    begin
        perform * from public.list_firebase_membership_events(
            'phase243-target', v_org, 50, 0
        );
        raise exception 'Non-admin member read organization membership audit';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform * from public.list_firebase_membership_events(
            'phase243-owner', v_org, 101, 0
        );
        raise exception 'Audit read accepted a page size above 100';
    exception when invalid_parameter_value then
        null;
    end;

    if has_function_privilege(
        'anon',
        'public.list_firebase_membership_events(text,uuid,integer,integer)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.list_firebase_membership_events(text,uuid,integer,integer)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.list_firebase_membership_events(text,uuid,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Membership audit RPC grants are not service_role-only';
    end if;
end
$firebase_membership_audit$;


do $firebase_member_directory$
declare
    v_org uuid := 'a2430000-0000-4000-8000-000000000100';
    v_rows integer;
begin
    perform set_config('request.jwt.claim.role', 'service_role', true);

    select count(*) into v_rows
      from public.list_firebase_org_members(
          'phase243-owner', v_org, 100, 0
      );
    if v_rows < 4 then
        raise exception 'Owner member directory did not return expected Firebase memberships';
    end if;

    begin
        perform * from public.list_firebase_org_members(
            'phase243-target', v_org, 50, 0
        );
        raise exception 'Non-admin member read the Firebase member directory';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform * from public.list_firebase_org_members(
            'phase243-owner', v_org, 101, 0
        );
        raise exception 'Member directory accepted a page size above 100';
    exception when invalid_parameter_value then
        null;
    end;

    if has_function_privilege(
        'anon',
        'public.list_firebase_org_members(text,uuid,integer,integer)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.list_firebase_org_members(text,uuid,integer,integer)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.list_firebase_org_members(text,uuid,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Firebase member directory RPC grants are not service_role-only';
    end if;
end
$firebase_member_directory$;


do $firebase_invite_directory$
declare
    v_org uuid := 'a2430000-0000-4000-8000-000000000100';
    v_rows integer;
begin
    perform set_config('request.jwt.claim.role', 'service_role', true);

    select count(*) into v_rows
      from public.list_firebase_org_invites(
          'phase243-owner', v_org, 100, 0
      );
    if v_rows < 2 then
        raise exception 'Owner invitation directory did not return expected invitations';
    end if;

    if exists (
        select 1
          from public.list_firebase_org_invites(
              'phase243-owner', v_org, 100, 0
          ) as invite_row
         where to_jsonb(invite_row) ? 'token_hash'
    ) then
        raise exception 'Invitation directory exposed a token hash';
    end if;

    begin
        perform * from public.list_firebase_org_invites(
            'phase243-target', v_org, 50, 0
        );
        raise exception 'Non-admin member read the invitation directory';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform * from public.list_firebase_org_invites(
            'phase243-owner', v_org, 101, 0
        );
        raise exception 'Invitation directory accepted a page size above 100';
    exception when invalid_parameter_value then
        null;
    end;

    if has_function_privilege(
        'anon',
        'public.list_firebase_org_invites(text,uuid,integer,integer)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.list_firebase_org_invites(text,uuid,integer,integer)',
        'EXECUTE'
    ) or not has_function_privilege(
        'service_role',
        'public.list_firebase_org_invites(text,uuid,integer,integer)',
        'EXECUTE'
    ) then
        raise exception 'Firebase invitation directory RPC grants are not service_role-only';
    end if;
end
$firebase_invite_directory$;

rollback;

select 'Firebase membership lifecycle contract passed' as result;
