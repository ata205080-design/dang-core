from dang.privacy.manifest import (
    USER_DELETION_IDENTITY_FINALIZER,
    USER_DELETION_REQUIRED_RESOURCES,
    USER_DELETION_RESOURCE_SOURCES,
)


def test_user_deletion_manifest_covers_every_live_user_data_domain():
    assert USER_DELETION_REQUIRED_RESOURCES == frozenset({
        "profile",
        "user_settings",
        "personal_conversations",
        "organization_memberships",
        "organization_ownership",
        "organization_conversations",
        "storage_ownership",
        "agent_run_attribution",
        "audit_actor_attribution",
        "tenant_creator_attribution",
        "approval_execution_payloads",
        "approval_operation_identity",
    })
    assert set(USER_DELETION_RESOURCE_SOURCES) == USER_DELETION_REQUIRED_RESOURCES
    assert USER_DELETION_IDENTITY_FINALIZER == "supabase_auth_admin"


def test_manifest_keeps_organization_and_personal_conversation_scopes_separate():
    assert USER_DELETION_RESOURCE_SOURCES["personal_conversations"] == (
        "public.conversations", "public.messages"
    )
    assert USER_DELETION_RESOURCE_SOURCES["organization_conversations"] == (
        "public.conversations", "public.messages"
    )
