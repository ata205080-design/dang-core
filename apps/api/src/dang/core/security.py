"""Compatibility exports for the existing Supabase identity boundary.

Authentication and membership verification remain implemented by the established
SupabaseIdentityProvider. This module provides the target core import path without
creating a second token-verification implementation.
"""

from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)

__all__ = [
    "IdentityAuthenticationError",
    "IdentityAuthorizationError",
    "IdentityProviderUnavailableError",
    "SupabaseIdentityProvider",
]
