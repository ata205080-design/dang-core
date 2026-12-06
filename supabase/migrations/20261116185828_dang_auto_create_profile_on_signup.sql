-- DANG BASELINE RECONSTRUCTION
-- Version: 20261116185828_dang_auto_create_profile_on_signup
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create or replace function private.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $function$
begin
    insert into public.profiles (id)
    values (new.id)
    on conflict (id) do nothing;

    return new;
end;
$function$;

revoke all on function private.handle_new_user() from public, anon,
    authenticated, service_role;

drop trigger if exists on_auth_user_created on auth.users;

create trigger on_auth_user_created
after insert on auth.users
for each row execute function private.handle_new_user();

commit;
