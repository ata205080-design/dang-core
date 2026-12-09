-- Dedicated DANG Staging only. This is not the production Firebase linking migration.
begin;
do $$
begin
  if to_regnamespace('dang_staging_private') is null
     or to_regprocedure('dang_staging_private.staging_active_org(uuid)') is null
     or to_regprocedure('public.dang_staff_dm_inbox(uuid,uuid,integer,uuid)') is null
     or to_regprocedure('public.resolve_firebase_supabase_user_id(text)') is not null then
    raise exception 'Expected the unused, dedicated DANG staging identity fixtures';
  end if;
end;
$$;

create table dang_staging_private.mobile_firebase_links (
  firebase_uid text collate "C" primary key
    check (char_length(firebase_uid) between 1 and 128 and btrim(firebase_uid) = firebase_uid),
  supabase_user_id uuid not null unique references auth.users(id) on delete cascade,
  linked_at timestamptz not null default now(),
  revoked_at timestamptz,
  check (revoked_at is null or revoked_at >= linked_at)
);
alter table dang_staging_private.mobile_firebase_links enable row level security;
revoke all on table dang_staging_private.mobile_firebase_links
  from public, anon, authenticated, service_role;
grant usage on schema dang_staging_private to service_role;
grant select on table dang_staging_private.mobile_firebase_links to service_role;

create function public.resolve_firebase_supabase_user_id(p_firebase_uid text)
returns uuid language sql stable security invoker set search_path = '' as $$
  select link.supabase_user_id
  from dang_staging_private.mobile_firebase_links link
  where link.firebase_uid = p_firebase_uid and link.revoked_at is null;
$$;
revoke all on function public.resolve_firebase_supabase_user_id(text) from public, anon, authenticated;
grant execute on function public.resolve_firebase_supabase_user_id(text) to service_role;
commit;
