-- DANG BASELINE RECONSTRUCTION
-- Version: 20261126151030_dang_rls_policy_performance_and_fk_indexes
-- Provenance: reconstructed from the canonical DANG live catalog on 2026-12-07.
-- This is a clean-install source reconstruction, not the original historical byte stream.
-- It is not to be re-applied to the already-migrated canonical project.

begin;

create index organizations_created_by_idx
    on public.organizations (created_by);

create index organization_members_user_idx
    on public.organization_members (user_id, status);

create index organization_members_org_role_idx
    on public.organization_members (organization_id, role, status);

create index organization_members_org_department_idx
    on public.organization_members (organization_id, department_id);

create index departments_organization_id_id_key_idx
    on public.departments (organization_id, id);

create index agents_created_by_idx
    on public.agents (created_by);

create index agents_org_enabled_idx
    on public.agents (organization_id, is_enabled);

create index workflow_registry_organization_id_idx
    on public.workflow_registry (organization_id);

create index tool_registry_organization_id_idx
    on public.tool_registry (organization_id);

create index agent_runs_org_agent_idx
    on public.agent_runs (organization_id, agent_id);

create index agent_runs_org_created_idx
    on public.agent_runs (organization_id, created_at desc);

create index agent_runs_user_created_idx
    on public.agent_runs (user_id, created_at desc);

create index audit_events_actor_user_idx
    on public.audit_events (actor_user_id);

create index audit_events_org_created_idx
    on public.audit_events (organization_id, created_at desc);

create index conversations_org_agent_idx
    on public.conversations (organization_id, agent_id);

create index conversations_org_user_idx
    on public.conversations (organization_id, user_id, created_at desc);

create index knowledge_documents_created_by_idx
    on public.knowledge_documents (created_by);

create index knowledge_documents_org_agent_idx
    on public.knowledge_documents (organization_id, agent_id);

create index knowledge_documents_org_status_idx
    on public.knowledge_documents (organization_id, status);

create index knowledge_chunks_org_doc_idx
    on public.knowledge_chunks (organization_id, document_id);

create index knowledge_chunks_embedding_hnsw
    on public.knowledge_chunks
    using hnsw (embedding extensions.vector_cosine_ops)
    where embedding is not null;

commit;
