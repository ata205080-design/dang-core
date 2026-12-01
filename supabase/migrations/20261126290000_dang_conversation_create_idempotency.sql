begin;

create table public.agent_conversation_receipts (
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    user_id uuid not null
        references auth.users(id) on delete cascade,
    request_id uuid not null,
    conversation_id uuid not null
        references public.conversations(id) on delete cascade,
    title_hash text not null,
    created_at timestamptz not null default now(),
    primary key (organization_id, user_id, request_id)
);

alter table public.agent_conversation_receipts enable row level security;

grant select, insert on public.agent_conversation_receipts to authenticated;
grant select, insert on public.agent_conversation_receipts to service_role;

create policy agent_conversation_receipts_select_scoped
    on public.agent_conversation_receipts
    for select to authenticated
    using (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = agent_conversation_receipts.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = agent_conversation_receipts.organization_id
        )
    );

create policy agent_conversation_receipts_insert_scoped
    on public.agent_conversation_receipts
    for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = agent_conversation_receipts.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = agent_conversation_receipts.organization_id
        )
    );

drop function if exists public.create_agent_conversation(uuid, text);

create or replace function public.create_agent_conversation(
    p_organization_id uuid,
    p_request_id uuid,
    p_title text default null
)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_conversation_id uuid;
    v_title text;
    v_title_hash text;
    v_existing_hash text;
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_request_id is null
       or not private.is_org_member(p_organization_id) then
        raise insufficient_privilege using message = 'Active organization membership and request ID are required';
    end if;

    v_title := left(coalesce(nullif(btrim(p_title), ''), 'New conversation'), 160);
    v_title_hash := md5(v_title);

    perform pg_advisory_xact_lock(
        hashtextextended(
            p_organization_id::text || ':' || auth.uid()::text || ':' || p_request_id::text,
            0
        )
    );

    select receipt.conversation_id, receipt.title_hash
      into v_conversation_id, v_existing_hash
      from public.agent_conversation_receipts receipt
     where receipt.organization_id = p_organization_id
       and receipt.user_id = auth.uid()
       and receipt.request_id = p_request_id;

    if v_conversation_id is not null then
        if v_existing_hash <> v_title_hash then
            raise unique_violation using message = 'Request ID was reused with a different conversation title';
        end if;
        return v_conversation_id;
    end if;

    insert into public.conversations (user_id, organization_id, title)
    values (auth.uid(), p_organization_id, v_title)
    returning id into v_conversation_id;

    insert into public.agent_conversation_receipts (
        organization_id, user_id, request_id, conversation_id, title_hash
    )
    values (
        p_organization_id, auth.uid(), p_request_id, v_conversation_id, v_title_hash
    );

    return v_conversation_id;
end;
$function$;

revoke all on function public.create_agent_conversation(uuid, uuid, text)
    from public, anon;
grant execute on function public.create_agent_conversation(uuid, uuid, text)
    to authenticated;

commit;
