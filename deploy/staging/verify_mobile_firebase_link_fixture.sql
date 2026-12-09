-- Roll back all identities and associations even when the smoke test succeeds.
begin;
do $$
begin
  if has_function_privilege('anon', 'public.resolve_firebase_supabase_user_id(text)', 'execute')
    or has_function_privilege('authenticated', 'public.resolve_firebase_supabase_user_id(text)', 'execute')
    or has_table_privilege('authenticated', 'dang_staging_private.mobile_firebase_links', 'select')
    or has_table_privilege('service_role', 'dang_staging_private.mobile_firebase_links', 'insert')
    or has_table_privilege('service_role', 'dang_staging_private.mobile_firebase_links', 'update') then
    raise exception 'Mobile identity permissions are not as expected';
  end if;
end;
$$;

insert into auth.users(id, email) values
 ('f5aa1000-0000-4000-8000-000000000001', 'fixture-mobile-alpha@example.invalid'),
 ('f5aa1000-0000-4000-8000-000000000002', 'fixture-mobile-beta@example.invalid');
insert into dang_staging_private.mobile_firebase_links(firebase_uid,supabase_user_id,revoked_at) values
 ('fixture-mobile-alpha','f5aa1000-0000-4000-8000-000000000001',null),
 ('fixture-mobile-beta','f5aa1000-0000-4000-8000-000000000002',now());

set local role service_role;
do $$
begin
  if public.resolve_firebase_supabase_user_id('fixture-mobile-alpha')
       is distinct from 'f5aa1000-0000-4000-8000-000000000001'::uuid
    or public.resolve_firebase_supabase_user_id('fixture-mobile-beta') is not null
    or public.resolve_firebase_supabase_user_id('FIXTURE-MOBILE-ALPHA') is not null
    or public.resolve_firebase_supabase_user_id('unknown') is not null then
    raise exception 'Mobile identity was not resolved or revoked as expected';
  end if;
end;
$$;
rollback;
