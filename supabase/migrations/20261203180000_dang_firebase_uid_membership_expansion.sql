-- Expand organization membership to verified Firebase UID principals.
-- Existing Supabase UUID identities remain intact; no automatic identity linking occurs.
-- Apply only through the reviewed migration process.

begin;

create table public.firebase_users (
    firebase_uid text primary key
        check (
            pg_catalog.char_length(firebase_uid) between 1 and 128
            and firebase_uid = pg_catalog.btrim(firebase_uid)
            and firebase_uid !~ '[[:cntrl:]]'
        ),
    created_at timestamptz not null default now()
);

alter table public.firebase_users enable row level security;
revoke all on public.firebase_users from public, anon, authenticated, service_role;

alter table public.organization_members
    alter column user_id drop not null;

alter table public.organization_members
    add column firebase_uid text;

alter table public.organization_members
    add constraint organization_members_firebase_uid_fkey
        foreign key (firebase_uid)
        references public.firebase_users(firebase_uid)
        on delete restrict;

alter table public.organization_members
    add constraint organization_members_firebase_uid_format
        check (
            firebase_uid is null
            or (
                pg_catalog.char_length(firebase_uid) between 1 and 128
                and firebase_uid = pg_catalog.btrim(firebase_uid)
                and firebase_uid !~ '[[:cntrl:]]'
            )
        );

alter table public.organization_members
    add constraint organization_members_identity_present
        check (user_id is not null or firebase_uid is not null);

create unique index organization_members_org_firebase_uid_key
    on public.organization_members (organization_id, firebase_uid)
    where firebase_uid is not null;

-- Keep legacy Supabase-authenticated membership administration working, but
-- never let an authenticated client create, change, or delete Firebase bindings.
drop policy if exists organization_members_insert_admin on public.organization_members;
create policy organization_members_insert_admin
on public.organization_members
for insert
to authenticated
with check (
    firebase_uid is null
    and role <> 'owner'
    and private.has_org_role(organization_id, array['owner'::text, 'admin'::text])
);

drop policy if exists organization_members_update_admin on public.organization_members;
create policy organization_members_update_admin
on public.organization_members
for update
to authenticated
using (
    firebase_uid is null
    and role <> 'owner'
    and private.has_org_role(organization_id, array['owner'::text, 'admin'::text])
)
with check (
    firebase_uid is null
    and role <> 'owner'
    and private.has_org_role(organization_id, array['owner'::text, 'admin'::text])
);

drop policy if exists organization_members_delete_admin on public.organization_members;
create policy organization_members_delete_admin
on public.organization_members
for delete
to authenticated
using (
    firebase_uid is null
    and role <> 'owner'
    and private.has_org_role(organization_id, array['owner'::text, 'admin'::text])
);

create or replace function private.is_firebase_org_member(
    p_firebase_uid text,
    p_organization_id uuid
)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public
as $function$
    select
        p_firebase_uid is not null
        and pg_catalog.char_length(p_firebase_uid) between 1 and 128
        and p_firebase_uid = pg_catalog.btrim(p_firebase_uid)
        and exists (
            select 1
            from public.organization_members m
            join public.organizations o
              on o.id = m.organization_id
             and o.status = 'active'
            where m.firebase_uid = p_firebase_uid
              and m.organization_id = p_organization_id
              and m.status = 'active'
        );
$function$;

create or replace function private.has_firebase_org_role(
    p_firebase_uid text,
    p_organization_id uuid,
    p_roles text[]
)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public
as $function$
    select
        p_firebase_uid is not null
        and pg_catalog.char_length(p_firebase_uid) between 1 and 128
        and p_firebase_uid = pg_catalog.btrim(p_firebase_uid)
        and p_roles is not null
        and exists (
            select 1
            from public.organization_members m
            join public.organizations o
              on o.id = m.organization_id
             and o.status = 'active'
            where m.firebase_uid = p_firebase_uid
              and m.organization_id = p_organization_id
              and m.status = 'active'
              and m.role = any(p_roles)
        );
$function$;

revoke all on function private.is_firebase_org_member(text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function private.has_firebase_org_role(text, uuid, text[])
    from public, anon, authenticated, service_role;

create or replace function public.resolve_firebase_chat_membership(
    p_firebase_uid text,
    p_organization_id uuid
)
returns table (
    organization_id uuid,
    role text
)
language plpgsql
security definer
set search_path = ''
as $function$
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for Firebase membership lookup'
            using errcode = '42501';
    end if;

    if p_firebase_uid is null
       or pg_catalog.char_length(p_firebase_uid) not between 1 and 128
       or p_firebase_uid <> pg_catalog.btrim(p_firebase_uid)
       or p_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null then
        raise exception 'Invalid Firebase membership lookup input'
            using errcode = '22023';
    end if;

    return query
    select m.organization_id, m.role
      from public.organization_members m
      join public.organizations o
        on o.id = m.organization_id
       and o.status = 'active'
     where m.firebase_uid = p_firebase_uid
       and m.organization_id = p_organization_id
       and m.status = 'active';
end;
$function$;

revoke all on function public.resolve_firebase_chat_membership(text, uuid)
    from public, anon, authenticated, service_role;
grant execute on function public.resolve_firebase_chat_membership(text, uuid)
    to service_role;

comment on table public.firebase_users is
    'Application identity anchors for verified Firebase UID subjects; does not imply organization membership.';
comment on column public.organization_members.firebase_uid is
    'Verified Firebase UID principal; populated only by trusted server-side membership provisioning.';
comment on function public.resolve_firebase_chat_membership(text, uuid) is
    'Resolves active Firebase UID membership for one caller-selected organization; execute is service_role only.';

commit;
