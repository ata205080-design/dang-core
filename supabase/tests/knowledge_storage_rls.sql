begin;

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'),
    ('cccccccc-cccc-4ccc-8ccc-cccccccccccc');

create table public.test_storage_memberships (
    organization_id uuid not null,
    user_id uuid not null,
    role text not null,
    status text not null
);

insert into public.test_storage_memberships (organization_id, user_id, role, status)
values
    ('11111111-1111-4111-8111-111111111111', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'owner', 'active'),
    ('11111111-1111-4111-8111-111111111111', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'viewer', 'active'),
    ('22222222-2222-4222-8222-222222222222', 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', 'owner', 'active');

create or replace function private.is_org_member(p_org_id uuid)
returns boolean language sql stable security definer set search_path = ''
as $function$
    select exists (
        select 1 from public.test_storage_memberships membership
        where membership.organization_id = p_org_id
          and membership.user_id = auth.uid()
          and membership.status = 'active'
    );
$function$;

create or replace function private.has_org_role(p_org_id uuid, p_roles text[])
returns boolean language sql stable security definer set search_path = ''
as $function$
    select exists (
        select 1 from public.test_storage_memberships membership
        where membership.organization_id = p_org_id
          and membership.user_id = auth.uid()
          and membership.status = 'active'
          and membership.role = any(p_roles)
    );
$function$;

grant usage on schema private to authenticated;
grant execute on function private.is_org_member(uuid) to authenticated;
grant execute on function private.has_org_role(uuid, text[]) to authenticated;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('dang-knowledge', 'dang-knowledge', false, 104857600, array['text/plain'])
on conflict (id) do nothing;

do $mime_contract$
declare
    v_allowed text[];
begin
    select allowed_mime_types
      into v_allowed
      from storage.buckets
     where id = 'dang-knowledge';

    if v_allowed is null
       or not (
           v_allowed @> array[
               'text/plain',
               'text/csv',
               'application/pdf',
               'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
               'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
               'application/vnd.openxmlformats-officedocument.presentationml.presentation',
               'image/jpeg',
               'image/png'
           ]::text[]
       ) then
        raise exception 'Knowledge bucket is missing a required document/image MIME type';
    end if;

    if 'application/octet-stream' = any(v_allowed) then
        raise exception 'Knowledge bucket must not allow generic application/octet-stream uploads';
    end if;
end;
$mime_contract$;

insert into storage.objects (bucket_id, name)
values (
    'dang-knowledge',
    '22222222-2222-4222-8222-222222222222/77777777-7777-4777-8777-777777777777/other.txt'
);

set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', true);

insert into storage.objects (bucket_id, name)
values (
    'dang-knowledge',
    '11111111-1111-4111-8111-111111111111/33333333-3333-4333-8333-333333333333/own.txt'
);

do $owner$
declare
    v_visible integer;
    v_updated integer;
begin
    select count(*) into v_visible
      from storage.objects
     where bucket_id = 'dang-knowledge';
    if v_visible <> 1 then
        raise exception 'Owner must see only their own organization objects';
    end if;

    update storage.objects
       set metadata = jsonb_build_object('updated_by', 'owner')
     where bucket_id = 'dang-knowledge' and name like '%/own.txt';
    get diagnostics v_updated = row_count;
    if v_updated <> 1 then
        raise exception 'Operator-level member must update an organization knowledge object';
    end if;

    begin
        update storage.objects
           set name = '22222222-2222-4222-8222-222222222222/99999999-9999-4999-8999-999999999999/cross-tenant.txt'
         where bucket_id = 'dang-knowledge' and name like '%/own.txt';
        raise exception 'Cross-tenant object move unexpectedly succeeded';
    exception when insufficient_privilege then null;
    end;

    begin
        insert into storage.objects (bucket_id, name)
        values (
            'dang-knowledge',
            '22222222-2222-4222-8222-222222222222/88888888-8888-4888-8888-888888888888/cross-tenant.txt'
        );
        raise exception 'Cross-tenant object upload unexpectedly succeeded';
    exception when insufficient_privilege then null;
    end;

    begin
        insert into storage.objects (bucket_id, name)
        values (
            'dang-knowledge',
            '11111111-1111-4111-8111-111111111111/not-a-document-id/nested/file.txt'
        );
        raise exception 'Malformed object path unexpectedly succeeded';
    exception when insufficient_privilege then null;
    end;
end;
$owner$;

set local role authenticated;
select set_config('request.jwt.claim.sub', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', true);

do $viewer$
declare
    v_visible integer;
    v_deleted integer;
    v_updated integer;
begin
    select count(*) into v_visible
      from storage.objects
     where bucket_id = 'dang-knowledge';
    if v_visible <> 1 then
        raise exception 'Viewer must read organization knowledge objects';
    end if;

    begin
        insert into storage.objects (bucket_id, name)
        values (
            'dang-knowledge',
            '11111111-1111-4111-8111-111111111111/44444444-4444-4444-8444-444444444444/viewer.txt'
        );
        raise exception 'Viewer unexpectedly uploaded a knowledge object';
    exception when insufficient_privilege then null;
    end;

    delete from storage.objects
     where bucket_id = 'dang-knowledge'
       and name like '%/own.txt';
    get diagnostics v_deleted = row_count;
    if v_deleted <> 0 then
        raise exception 'Viewer unexpectedly deleted a knowledge object';
    end if;
end;
$viewer$;

rollback;
