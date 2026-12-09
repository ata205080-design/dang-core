-- Capture organization membership and permission mutations at the database boundary.
-- Trigger writes are part of the same transaction as the membership mutation.
begin;

create or replace function public.audit_organization_membership_change()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_organization_id uuid;
    v_user_id uuid;
    v_previous_role text;
    v_new_role text;
    v_status text;
begin
    if tg_op = 'INSERT' then
        v_organization_id := new.organization_id;
        v_user_id := new.user_id;
        v_previous_role := null;
        v_new_role := new.role;
        v_status := new.status;
    elsif tg_op = 'UPDATE' then
        if old.role is not distinct from new.role
           and old.status is not distinct from new.status then
            return new;
        end if;
        v_organization_id := new.organization_id;
        v_user_id := new.user_id;
        v_previous_role := old.role;
        v_new_role := new.role;
        v_status := new.status;
    else
        v_organization_id := old.organization_id;
        v_user_id := old.user_id;
        v_previous_role := old.role;
        v_new_role := null;
        v_status := 'removed';
    end if;

    -- Organization deletion cascades must not be blocked by an audit row
    -- whose tenant parent is itself being deleted.
    if exists (
        select 1 from public.organizations o where o.id = v_organization_id
    ) then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id,
            outcome, details
        ) values (
            v_organization_id,
            auth.uid(),
            'organization.permission.changed',
            'user',
            v_user_id::text,
            'success',
            jsonb_build_object(
                'previous_role', v_previous_role,
                'new_role', v_new_role,
                'status', v_status,
                'source', 'database_trigger'
            )
        );
    end if;

    if tg_op = 'DELETE' then
        return old;
    end if;
    return new;
end;
$function$;

revoke all on function public.audit_organization_membership_change()
    from public, anon, authenticated, service_role;

drop trigger if exists organization_membership_audit_events
    on public.organization_members;

create trigger organization_membership_audit_events
    after insert or update or delete on public.organization_members
    for each row execute function public.audit_organization_membership_change();

commit;
