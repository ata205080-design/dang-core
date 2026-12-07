-- Minimal Supabase platform primitives for a disposable baseline replay.
-- This fixture intentionally contains no DANG application tables.

do $roles$
begin
    create role anon nologin;
exception when duplicate_object then null;
end
$roles$;

do $roles$
begin
    create role authenticated nologin;
exception when duplicate_object then null;
end
$roles$;

do $roles$
begin
    create role service_role nologin bypassrls;
exception when duplicate_object then null;
end
$roles$;

create schema if not exists auth;

create table auth.users (
    id uuid primary key,
    email text unique,
    raw_user_meta_data jsonb not null default '{}'::jsonb,
    raw_app_meta_data jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    deleted_at timestamptz
);

create or replace function auth.uid()
returns uuid
language sql
stable
set search_path = pg_catalog
as $function$
    select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid;
$function$;

create or replace function auth.role()
returns text
language sql
stable
set search_path = pg_catalog
as $function$
    select nullif(current_setting('request.jwt.claim.role', true), '');
$function$;

grant usage on schema auth to authenticated, service_role;
grant execute on function auth.uid() to authenticated, service_role;
grant execute on function auth.role() to authenticated, service_role;
