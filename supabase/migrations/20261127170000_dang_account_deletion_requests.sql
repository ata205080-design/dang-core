begin;

create table public.account_deletion_requests (
    id uuid primary key default gen_random_uuid(),
    user_id uuid references auth.users(id) on delete set null,
    status text not null default 'requested'
        check (status in ('requested', 'processing', 'completed', 'rejected', 'cancelled')),
    requested_at timestamptz not null default now(),
    processed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (status in ('requested', 'processing') and processed_at is null)
        or (status in ('completed', 'rejected', 'cancelled') and processed_at is not null)
    )
);

create unique index account_deletion_requests_one_open_per_user
    on public.account_deletion_requests (user_id)
    where user_id is not null and status in ('requested', 'processing');

create index account_deletion_requests_status_requested_at_idx
    on public.account_deletion_requests (status, requested_at)
    where status in ('requested', 'processing');

alter table public.account_deletion_requests enable row level security;

create policy account_deletion_requests_select_own
    on public.account_deletion_requests
    for select to authenticated
    using (user_id = (select auth.uid()));

create policy account_deletion_requests_insert_own
    on public.account_deletion_requests
    for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and status = 'requested'
        and processed_at is null
    );

revoke all on public.account_deletion_requests from public, anon;
revoke update, delete on public.account_deletion_requests from authenticated;
grant select, insert on public.account_deletion_requests to authenticated;
grant all on public.account_deletion_requests to service_role;

create or replace function public.request_account_deletion()
returns table (
    request_id uuid,
    status text,
    requested_at timestamptz,
    was_existing boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_user_id uuid := auth.uid();
    v_request public.account_deletion_requests%rowtype;
begin
    if v_user_id is null then
        raise exception 'Authenticated user is required'
            using errcode = '42501';
    end if;

    select r.* into v_request
      from public.account_deletion_requests as r
     where r.user_id = v_user_id
       and r.status in ('requested', 'processing')
     order by r.requested_at desc
     limit 1
     for update;

    if found then
        return query select v_request.id, v_request.status, v_request.requested_at, true;
        return;
    end if;

    begin
        insert into public.account_deletion_requests (user_id)
        values (v_user_id)
        returning * into v_request;
    exception when unique_violation then
        select r.* into v_request
          from public.account_deletion_requests as r
         where r.user_id = v_user_id
           and r.status in ('requested', 'processing')
         order by r.requested_at desc
         limit 1
         for update;
        if not found then
            raise;
        end if;
        return query select v_request.id, v_request.status, v_request.requested_at, true;
        return;
    end;

    return query select v_request.id, v_request.status, v_request.requested_at, false;
end;
$function$;

create or replace function public.get_account_deletion_request()
returns table (
    request_id uuid,
    status text,
    requested_at timestamptz,
    processed_at timestamptz
)
language sql
stable
security definer
set search_path = pg_catalog, public, auth
as $function$
    select r.id, r.status, r.requested_at, r.processed_at
      from public.account_deletion_requests r
     where r.user_id = auth.uid()
     order by r.requested_at desc
     limit 1;
$function$;

revoke all on function public.request_account_deletion() from public, anon;
revoke all on function public.get_account_deletion_request() from public, anon;
grant execute on function public.request_account_deletion() to authenticated;
grant execute on function public.get_account_deletion_request() to authenticated;

commit;
