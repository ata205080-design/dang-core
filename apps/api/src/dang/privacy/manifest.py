from __future__ import annotations

from types import MappingProxyType

USER_DELETION_RESOURCE_SOURCES = MappingProxyType({
    "profile": ("public.profiles",),
    "user_settings": ("public.user_settings",),
    "personal_conversations": ("public.conversations", "public.messages"),
    "organization_memberships": ("public.organization_members",),
    "organization_ownership": ("public.organizations", "public.organization_members"),
    "organization_conversations": ("public.conversations", "public.messages"),
    "storage_ownership": ("storage.objects", "storage.buckets"),
    "agent_run_attribution": ("public.agent_runs",),
    "audit_actor_attribution": ("public.audit_events",),
    "tenant_creator_attribution": ("public.agents", "public.knowledge_documents"),
    "approval_operation_identity": ("public.approval_requests", "public.agent_operations"),
})

USER_DELETION_REQUIRED_RESOURCES = frozenset(USER_DELETION_RESOURCE_SOURCES)
USER_DELETION_IDENTITY_FINALIZER = "supabase_auth_admin"
