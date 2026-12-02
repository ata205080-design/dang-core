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
    "approval_execution_payloads": ("public.approval_execution_payloads", "public.approval_requests"),
    "approval_operation_identity": ("public.approval_requests", "public.agent_operations"),
})

# Explicit dependency-conscious order. This is deliberately separate from the
# resource mapping so a key rename cannot silently reorder destructive work.
# Global preflight still runs before this sequence; Auth finalization runs last.
USER_DELETION_RESOURCE_ORDER = (
    "organization_ownership",
    "organization_conversations",
    "storage_ownership",
    "personal_conversations",
    "tenant_creator_attribution",
    "approval_execution_payloads",
    "approval_operation_identity",
    "agent_run_attribution",
    "audit_actor_attribution",
    "organization_memberships",
    "user_settings",
    "profile",
)

USER_DELETION_REQUIRED_RESOURCES = frozenset(USER_DELETION_RESOURCE_SOURCES)
if (
    len(USER_DELETION_RESOURCE_ORDER) != len(USER_DELETION_REQUIRED_RESOURCES)
    or set(USER_DELETION_RESOURCE_ORDER) != USER_DELETION_REQUIRED_RESOURCES
):
    raise RuntimeError("Account deletion order must cover every required resource exactly once")

USER_DELETION_IDENTITY_FINALIZER = "supabase_auth_admin"
