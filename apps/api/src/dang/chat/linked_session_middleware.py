from __future__ import annotations

import re
from uuid import UUID

import httpx
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
)
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityProviderUnavailableError,
)


class FirebaseLinkedSessionMiddleware(BaseHTTPMiddleware):
    """Optionally bind a legacy Supabase bearer session to its linked Firebase identity.

    Legacy endpoints continue to use the Supabase access token for RLS-bound RPCs.
    When X-Firebase-ID-Token is supplied, this middleware verifies both identities
    and rejects the request unless the database's one-to-one mapping matches.
    """

    def __init__(
        self,
        app,
        *,
        verifier,
        identity_provider,
        supabase_client,
        require_linked_session: bool = False,
    ) -> None:
        super().__init__(app)
        self._verifier = verifier
        self._identity_provider = identity_provider
        self._supabase_client = supabase_client
        self._require_linked_session = require_linked_session

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        path = request.url.path
        firebase_native_route = (
            path in {"/v1/chat", "/v1/health"}
            or path in {
                "/v1/identity/link/challenges",
                "/v1/identity/link/complete",
                "/v1/identity/link/status",
                "/v1/organizations/invitations/accept",
            }
            or re.fullmatch(
                r"/v1/organizations/[^/]+/members(?:/[^/]+(?:/role)?)?",
                path,
            )
            is not None
            or re.fullmatch(r"/v1/organizations/[^/]+/invites(?:/[^/]+)?", path)
            is not None
            or re.fullmatch(r"/v1/organizations/[^/]+/membership-audit", path)
            is not None
        )
        if firebase_native_route:
            return await call_next(request)

        firebase_token = request.headers.get("x-firebase-id-token")
        if firebase_token is None:
            if self._require_linked_session:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "A linked Firebase ID token is required"},
                )
            return await call_next(request)
        if not firebase_token or len(firebase_token) > 16_384 or not firebase_token.strip():
            return JSONResponse(
                status_code=401,
                content={"detail": "Firebase ID token is invalid"},
            )

        authorization = request.headers.get("authorization", "")
        scheme, separator, supabase_token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not supabase_token.strip():
            return JSONResponse(
                status_code=401,
                content={"detail": "Supabase bearer access token is required"},
            )

        try:
            firebase_uid = await self._verifier.verify(firebase_token.strip())
        except ChatAuthenticationError:
            return JSONResponse(
                status_code=401,
                content={"detail": "Firebase ID token is invalid"},
            )
        except ChatAuthenticationUnavailableError:
            return JSONResponse(
                status_code=503,
                content={"detail": "Firebase Auth is temporarily unavailable"},
            )

        try:
            supabase_user_id = await self._identity_provider.authenticate_user(
                access_token=supabase_token.strip()
            )
        except IdentityAuthenticationError:
            return JSONResponse(
                status_code=401,
                content={"detail": "Supabase access token is invalid"},
            )
        except IdentityProviderUnavailableError:
            return JSONResponse(
                status_code=503,
                content={"detail": "Supabase Auth is temporarily unavailable"},
            )

        try:
            mapped_user_id = await self._supabase_client.rpc(
                "resolve_firebase_supabase_user_id",
                {"p_firebase_uid": firebase_uid},
            )
        except (httpx.HTTPError, ValueError, TypeError):
            return JSONResponse(
                status_code=503,
                content={"detail": "Linked identity verification is temporarily unavailable"},
            )

        if mapped_user_id is None:
            return JSONResponse(
                status_code=403,
                content={"detail": "Firebase identity must be linked to this Supabase account"},
            )
        try:
            if isinstance(mapped_user_id, list) and len(mapped_user_id) == 1:
                row = mapped_user_id[0]
                mapped_user_id = (
                    next(iter(row.values()), None) if isinstance(row, dict) else row
                )
            mapped_uuid = UUID(str(mapped_user_id))
        except (TypeError, ValueError, AttributeError):
            return JSONResponse(
                status_code=503,
                content={"detail": "Linked identity verification returned an invalid response"},
            )

        if mapped_uuid != supabase_user_id:
            return JSONResponse(
                status_code=403,
                content={"detail": "Firebase and Supabase identities do not match"},
            )

        request.state.firebase_uid = firebase_uid
        request.state.supabase_user_id = supabase_user_id
        return await call_next(request)
