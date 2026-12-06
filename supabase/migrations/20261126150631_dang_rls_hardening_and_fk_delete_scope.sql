-- DANG BASELINE RECONSTRUCTION
-- Version: 20261126150631_dang_rls_hardening_and_fk_delete_scope
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

alter table public.organization_members
    add constraint organization_members_department_fk
    foreign key (organization_id, department_id)
    references public.departments (organization_id, id)
    on delete set null (department_id);

alter table public.conversations
    add constraint conversations_organization_id_fkey
    foreign key (organization_id)
    references public.organizations (id)
    on delete set null;

alter table public.conversations
    add constraint conversations_org_agent_fk
    foreign key (organization_id, agent_id)
    references public.agents (organization_id, id)
    on delete set null (agent_id);

alter table public.agent_runs
    add constraint agent_runs_org_agent_fk
    foreign key (organization_id, agent_id)
    references public.agents (organization_id, id)
    on delete set null (agent_id);

alter table public.knowledge_documents
    add constraint knowledge_documents_org_agent_fk
    foreign key (organization_id, agent_id)
    references public.agents (organization_id, id)
    on delete set null (agent_id);

alter table public.knowledge_chunks
    add constraint knowledge_chunks_org_document_fk
    foreign key (organization_id, document_id)
    references public.knowledge_documents (organization_id, id)
    on delete cascade;

create or replace function private.prevent_membership_identity_change()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $function$
begin
    if new.organization_id is distinct from old.organization_id
       or new.user_id is distinct from old.user_id then
        raise exception 'Membership organization and user are immutable';
    end if;

    return new;
end;
$function$;

revoke all on function private.prevent_membership_identity_change()
    from public, anon, authenticated, service_role;

create trigger organization_members_identity_immutable
before update on public.organization_members
for each row execute function private.prevent_membership_identity_change();

commit;
