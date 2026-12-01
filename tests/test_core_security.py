from __future__ import annotations

import pytest

from dang.core.permissions import require_role, role_is_allowed
from dang.core.security import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)
from dang.core.tenant import AuthenticatedOrganizationUser, TenantContext
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser as ExistingTenant,
)
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError as ExistingAuthenticationError,
)
from dang.integrations.supabase_identity import (
    SupabaseIdentityProvider as ExistingIdentityProvider,
)


def test_core_security_reuses_existing_supabase_identity_provider() -> None:
    assert SupabaseIdentityProvider is ExistingIdentityProvider
    assert IdentityAuthenticationError is ExistingAuthenticationError
    assert issubclass(IdentityAuthorizationError, RuntimeError)
    assert issubclass(IdentityProviderUnavailableError, RuntimeError)


def test_tenant_context_is_the_verified_membership_contract() -> None:
    assert TenantContext is ExistingTenant
    assert AuthenticatedOrganizationUser is ExistingTenant


def test_role_check_requires_known_role_and_explicit_allowlist() -> None:
    assert role_is_allowed("manager", {"owner", "manager"})
    assert not role_is_allowed("viewer", {"owner", "manager"})
    assert not role_is_allowed("superuser", {"superuser"})

    with pytest.raises(PermissionError):
        require_role("viewer", {"owner", "admin"})
