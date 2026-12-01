"""Tenant identity contracts backed by verified Supabase membership."""

from dang.integrations.supabase_identity import AuthenticatedOrganizationUser

TenantContext = AuthenticatedOrganizationUser

__all__ = ["AuthenticatedOrganizationUser", "TenantContext"]
