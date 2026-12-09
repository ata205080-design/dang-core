-- Disposable DANG Staging only. Not a complete production migration baseline.
-- Core tables are the definitions from the DANG baseline; intentionally no user data.
begin;
create table public.profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    display_name text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.organizations (
    id uuid primary key default gen_random_uuid(),
    name text not null
        check (length(btrim(name)) between 2 and 120),
    slug text not null unique
        check (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    status text not null default 'active'
        check (status in ('active', 'suspended')),
    default_locale text not null default 'fa'
        check (default_locale in ('fa', 'en', 'ar')),
    timezone text not null default 'Asia/Tehran',
    settings jsonb not null default '{}'::jsonb,
    created_by uuid not null
        references auth.users(id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.departments (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    name text not null
        check (length(btrim(name)) between 1 and 100),
    slug text not null
        check (slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    description text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint departments_organization_id_id_key
        unique (organization_id, id),
    constraint departments_organization_id_slug_key
        unique (organization_id, slug)
);

create table public.organization_members (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    user_id uuid not null
        references auth.users(id) on delete cascade,
    role text not null default 'viewer'
        check (role in ('owner', 'admin', 'manager', 'operator', 'viewer')),
    status text not null default 'active'
        check (status in ('active', 'suspended')),
    joined_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    department_id uuid,
    constraint organization_members_organization_id_user_id_key
        unique (organization_id, user_id)
);


alter table public.organizations enable row level security;
alter table public.departments enable row level security;
alter table public.organization_members enable row level security;
alter table public.profiles enable row level security;
revoke all on public.organizations, public.departments, public.organization_members, public.profiles
  from public, anon, authenticated;
grant select on public.organization_members to authenticated;
create schema if not exists dang_staging_private;
revoke all on schema dang_staging_private from public, anon, authenticated;
grant usage on schema dang_staging_private to authenticated;
create function dang_staging_private.staging_active_org(p_org uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.organizations where id = p_org and status = 'active');
$$;
revoke all on function dang_staging_private.staging_active_org(uuid) from public, anon, authenticated;
grant execute on function dang_staging_private.staging_active_org(uuid) to authenticated;
create policy staging_read_own_active_membership on public.organization_members for select
  to authenticated using (user_id = (select auth.uid()) and status = 'active' and dang_staging_private.staging_active_org(organization_id));
commit;
