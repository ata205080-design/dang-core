-- DANG BASELINE RECONSTRUCTION
-- Version: 20261116100324_dang_security_and_fk_index_hardening
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;
create extension if not exists vector with schema extensions;

grant usage on schema extensions to authenticated, service_role;
grant usage on type extensions.vector to authenticated, service_role;
grant execute on all functions in schema extensions to authenticated, service_role;

create table public.profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    display_name text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.user_settings (
    user_id uuid primary key references auth.users(id) on delete cascade,
    settings jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.conversations (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    title text not null default 'New conversation',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint conversations_id_user_id_key unique (id, user_id)
);

create table public.messages (
    id uuid primary key default gen_random_uuid(),
    conversation_id uuid not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    role text not null
        check (role in ('user', 'assistant', 'system')),
    content text not null,
    created_at timestamptz not null default now(),
    constraint messages_conversation_owner_fk
        foreign key (conversation_id, user_id)
        references public.conversations(id, user_id) on delete cascade
);

create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = pg_catalog
as $function$
begin
    new.updated_at := pg_catalog.now();
    return new;
end;
$function$;

create trigger profiles_set_updated_at
before update on public.profiles
for each row execute function public.set_updated_at();

create trigger user_settings_set_updated_at
before update on public.user_settings
for each row execute function public.set_updated_at();

create trigger conversations_set_updated_at
before update on public.conversations
for each row execute function public.set_updated_at();

alter table public.profiles enable row level security;
alter table public.user_settings enable row level security;
alter table public.conversations enable row level security;
alter table public.messages enable row level security;

revoke all on public.profiles, public.user_settings,
    public.conversations, public.messages from anon;

grant select, insert, update, delete on
    public.profiles, public.user_settings,
    public.conversations, public.messages
to authenticated;

grant all on public.profiles, public.user_settings,
    public.conversations, public.messages
to service_role;

create index conversations_user_created_idx
    on public.conversations (user_id, created_at desc);

create index messages_conversation_created_idx
    on public.messages (conversation_id, created_at);

create index messages_conversation_user_idx
    on public.messages (conversation_id, user_id);

create index messages_user_created_idx
    on public.messages (user_id, created_at desc);

commit;
