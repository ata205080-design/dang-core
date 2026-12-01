"""Shared FastAPI dependencies for application-owned runtime services."""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from dang.integrations.supabase_identity import SupabaseIdentityProvider
from dang.integrations.supabase_rest import SupabaseRestClient


def get_supabase_client(request: Request) -> SupabaseRestClient:
    client = getattr(request.app.state, "supabase_rest", None)
    if not isinstance(client, SupabaseRestClient):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is not configured",
        )
    return client


def get_identity_provider(request: Request) -> SupabaseIdentityProvider:
    provider = getattr(request.app.state, "identity_provider", None)
    if not isinstance(provider, SupabaseIdentityProvider):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity verification is not configured",
        )
    return provider
