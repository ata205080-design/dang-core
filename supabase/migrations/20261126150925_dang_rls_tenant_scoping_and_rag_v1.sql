-- DANG BASELINE RECONSTRUCTION
-- Version: 20261126150925_dang_rls_tenant_scoping_and_rag_v1
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public
as $function$
    select exists (
        select 1
          from public.organization_members member_row
         where member_row.organization_id = p_org_id
           and member_row.user_id = (select auth.uid())
           and member_row.status = 'active'
    );
$function$;

create or replace function private.has_org_role(
    p_org_id uuid,
    p_roles text[]
)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public
as $function$
    select exists (
        select 1
          from public.organization_members member_row
         where member_row.organization_id = p_org_id
           and member_row.user_id = (select auth.uid())
           and member_row.status = 'active'
           and member_row.role = any(p_roles)
    );
$function$;

revoke all on function private.is_org_member(uuid) from public, anon;
revoke all on function private.has_org_role(uuid, text[]) from public, anon;
grant execute on function private.is_org_member(uuid)
    to authenticated, service_role;
grant execute on function private.has_org_role(uuid, text[])
    to authenticated, service_role;

create or replace function public.create_organization(
    p_name text,
    p_slug text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_org_id uuid;
begin
    if auth.uid() is null then
        raise exception 'Authentication required' using errcode = '28000';
    end if;

    insert into public.organizations (name, slug, created_by)
    values (btrim(p_name), lower(btrim(p_slug)), auth.uid())
    returning id into v_org_id;

    insert into public.organization_members (
        organization_id, user_id, role, status
    )
    values (v_org_id, auth.uid(), 'owner', 'active');

    return v_org_id;
end;
$function$;

revoke all on function public.create_organization(text, text)
    from public, anon;
grant execute on function public.create_organization(text, text)
    to authenticated, service_role;

create or replace function public.search_knowledge_chunks(
    p_organization_id uuid,
    p_query_embedding extensions.vector,
    p_match_count integer default 8,
    p_agent_id uuid default null
)
returns table (
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
set search_path = pg_catalog, public, extensions, private
as $function$
    select
        chunk.id,
        chunk.document_id,
        chunk.content,
        chunk.metadata,
        (1 - (chunk.embedding <=> p_query_embedding))::real as similarity
    from public.knowledge_chunks chunk
    join public.knowledge_documents document
      on document.id = chunk.document_id
     and document.organization_id = chunk.organization_id
    where p_organization_id is not null
      and chunk.organization_id = p_organization_id
      and document.status = 'ready'
      and (
          p_agent_id is null
          or document.agent_id is null
          or document.agent_id = p_agent_id
      )
      and chunk.embedding is not null
      and private.is_org_member(p_organization_id)
    order by chunk.embedding <=> p_query_embedding
    limit greatest(1, least(coalesce(p_match_count, 8), 50));
$function$;

revoke all on function public.search_knowledge_chunks(
    uuid, extensions.vector, integer, uuid
) from public, anon;
grant execute on function public.search_knowledge_chunks(
    uuid, extensions.vector, integer, uuid
) to authenticated, service_role;

-- Profiles and per-user settings.
create policy profiles_select_own on public.profiles
for select to authenticated
using ((select auth.uid()) = id);

create policy profiles_insert_own on public.profiles
for insert to authenticated
with check ((select auth.uid()) = id);

create policy profiles_update_own on public.profiles
for update to authenticated
using ((select auth.uid()) = id)
with check ((select auth.uid()) = id);

create policy profiles_delete_own on public.profiles
for delete to authenticated
using ((select auth.uid()) = id);

create policy user_settings_select_own on public.user_settings
for select to authenticated
using ((select auth.uid()) = user_id);

create policy user_settings_insert_own on public.user_settings
for insert to authenticated
with check ((select auth.uid()) = user_id);

create policy user_settings_update_own on public.user_settings
for update to authenticated
using ((select auth.uid()) = user_id)
with check ((select auth.uid()) = user_id);

create policy user_settings_delete_own on public.user_settings
for delete to authenticated
using ((select auth.uid()) = user_id);

-- Organization and membership boundaries.
create policy organizations_select_member on public.organizations
for select to authenticated
using (private.is_org_member(id));

create policy organizations_update_admin on public.organizations
for update to authenticated
using (private.has_org_role(id, array['owner', 'admin']::text[]))
with check (private.has_org_role(id, array['owner', 'admin']::text[]));

create policy organization_members_select on public.organization_members
for select to authenticated
using (
    user_id = (select auth.uid())
    or private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy organization_members_insert_admin on public.organization_members
for insert to authenticated
with check (
    role <> 'owner'
    and private.has_org_role(
        organization_id, array['owner', 'admin']::text[]
    )
);

create policy organization_members_update_admin on public.organization_members
for update to authenticated
using (
    role <> 'owner'
    and private.has_org_role(
        organization_id, array['owner', 'admin']::text[]
    )
)
with check (
    role <> 'owner'
    and private.has_org_role(
        organization_id, array['owner', 'admin']::text[]
    )
);

create policy organization_members_delete_admin on public.organization_members
for delete to authenticated
using (
    role <> 'owner'
    and private.has_org_role(
        organization_id, array['owner', 'admin']::text[]
    )
);

-- Organization configuration resources.
create policy departments_select_member on public.departments
for select to authenticated
using (private.is_org_member(organization_id));

create policy departments_insert_manage on public.departments
for insert to authenticated
with check (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy departments_update_manage on public.departments
for update to authenticated
using (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
)
with check (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy departments_delete_manage on public.departments
for delete to authenticated
using (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy agents_select_member on public.agents
for select to authenticated
using (private.is_org_member(organization_id));

create policy agents_insert_manage on public.agents
for insert to authenticated
with check (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy agents_update_manage on public.agents
for update to authenticated
using (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
)
with check (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy agents_delete_manage on public.agents
for delete to authenticated
using (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy workflow_registry_select_member on public.workflow_registry
for select to authenticated
using (private.is_org_member(organization_id));

create policy workflow_registry_insert_manage on public.workflow_registry
for insert to authenticated
with check (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

create policy workflow_registry_update_manage on public.workflow_registry
for update to authenticated
using (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
)
with check (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

create policy workflow_registry_delete_manage on public.workflow_registry
for delete to authenticated
using (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

create policy tool_registry_select_member on public.tool_registry
for select to authenticated
using (private.is_org_member(organization_id));

create policy tool_registry_insert_manage on public.tool_registry
for insert to authenticated
with check (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

create policy tool_registry_update_manage on public.tool_registry
for update to authenticated
using (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
)
with check (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

create policy tool_registry_delete_manage on public.tool_registry
for delete to authenticated
using (
    private.has_org_role(organization_id, array['owner', 'admin']::text[])
);

-- Run and audit visibility.
create policy agent_runs_select on public.agent_runs
for select to authenticated
using (
    user_id = (select auth.uid())
    or private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

create policy audit_events_select_admin on public.audit_events
for select to authenticated
using (
    private.has_org_role(
        organization_id, array['owner', 'admin', 'manager']::text[]
    )
);

-- Conversation ownership plus organization membership.
create policy conversations_select_scoped on public.conversations
for select to authenticated
using (
    user_id = (select auth.uid())
    and (
        organization_id is null
        or private.is_org_member(organization_id)
    )
);

create policy conversations_insert_scoped on public.conversations
for insert to authenticated
with check (
    user_id = (select auth.uid())
    and (
        organization_id is null
        or private.is_org_member(organization_id)
    )
);

create policy conversations_update_scoped on public.conversations
for update to authenticated
using (
    user_id = (select auth.uid())
    and (
        organization_id is null
        or private.is_org_member(organization_id)
    )
)
with check (
    user_id = (select auth.uid())
    and (
        organization_id is null
        or private.is_org_member(organization_id)
    )
);

create policy conversations_delete_scoped on public.conversations
for delete to authenticated
using (
    user_id = (select auth.uid())
    and (
        organization_id is null
        or private.is_org_member(organization_id)
    )
);

create policy messages_select_scoped on public.messages
for select to authenticated
using (
    user_id = (select auth.uid())
    and exists (
        select 1
          from public.conversations conversation_row
         where conversation_row.id = messages.conversation_id
           and conversation_row.user_id = (select auth.uid())
           and (
               conversation_row.organization_id is null
               or private.is_org_member(conversation_row.organization_id)
           )
    )
);

create policy messages_insert_scoped on public.messages
for insert to authenticated
with check (
    user_id = (select auth.uid())
    and exists (
        select 1
          from public.conversations conversation_row
         where conversation_row.id = messages.conversation_id
           and conversation_row.user_id = (select auth.uid())
           and (
               conversation_row.organization_id is null
               or private.is_org_member(conversation_row.organization_id)
           )
    )
);

create policy messages_update_scoped on public.messages
for update to authenticated
using (
    user_id = (select auth.uid())
    and exists (
        select 1
          from public.conversations conversation_row
         where conversation_row.id = messages.conversation_id
           and conversation_row.user_id = (select auth.uid())
           and (
               conversation_row.organization_id is null
               or private.is_org_member(conversation_row.organization_id)
           )
    )
)
with check (
    user_id = (select auth.uid())
    and exists (
        select 1
          from public.conversations conversation_row
         where conversation_row.id = messages.conversation_id
           and conversation_row.user_id = (select auth.uid())
           and (
               conversation_row.organization_id is null
               or private.is_org_member(conversation_row.organization_id)
           )
    )
);

create policy messages_delete_scoped on public.messages
for delete to authenticated
using (
    user_id = (select auth.uid())
    and exists (
        select 1
          from public.conversations conversation_row
         where conversation_row.id = messages.conversation_id
           and conversation_row.user_id = (select auth.uid())
           and (
               conversation_row.organization_id is null
               or private.is_org_member(conversation_row.organization_id)
           )
    )
);

-- RAG document and chunk visibility.
create policy knowledge_documents_select_member on public.knowledge_documents
for select to authenticated
using (private.is_org_member(organization_id));

create policy knowledge_documents_insert_manage on public.knowledge_documents
for insert to authenticated
with check (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

create policy knowledge_documents_update_manage on public.knowledge_documents
for update to authenticated
using (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
)
with check (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

create policy knowledge_documents_delete_manage on public.knowledge_documents
for delete to authenticated
using (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

create policy knowledge_chunks_select_member on public.knowledge_chunks
for select to authenticated
using (private.is_org_member(organization_id));

create policy knowledge_chunks_insert_manage on public.knowledge_chunks
for insert to authenticated
with check (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

create policy knowledge_chunks_update_manage on public.knowledge_chunks
for update to authenticated
using (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
)
with check (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

create policy knowledge_chunks_delete_manage on public.knowledge_chunks
for delete to authenticated
using (
    private.has_org_role(
        organization_id,
        array['owner', 'admin', 'manager', 'operator']::text[]
    )
);

-- Explicit least-privilege grants complement, but do not replace, RLS.
revoke all on all tables in schema public from anon;

grant select, insert, update, delete on
    public.profiles,
    public.user_settings,
    public.organizations,
    public.organization_members,
    public.departments,
    public.agents,
    public.workflow_registry,
    public.tool_registry,
    public.conversations,
    public.messages,
    public.knowledge_documents,
    public.knowledge_chunks
to authenticated;

grant select on public.agent_runs, public.audit_events to authenticated;

grant all on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;

commit;
