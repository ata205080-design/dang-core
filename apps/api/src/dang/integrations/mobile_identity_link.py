"""Verify the mobile identity pair against the reviewed server-side link map."""
from __future__ import annotations

import asyncio
import os
import re
from typing import Protocol
from uuid import UUID

import httpx

_ID_TOKEN = re.compile(r"[A-Za-z0-9._-]{1,16384}")


class InvalidFirebaseSession(RuntimeError):
    pass


class MobileLinkUnavailable(RuntimeError):
    pass


class FirebaseUidVerifier(Protocol):
    async def verify(self, token: str) -> str: ...


class FirebaseAdminUidVerifier:
    def __init__(self, project_id: str) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,62}", project_id):
            raise ValueError("A valid Firebase project ID is required")
        try:
            import firebase_admin
            from firebase_admin import auth
        except ImportError as exc:
            raise RuntimeError("The [mobile-auth] extra is required") from exc
        self._firebase = firebase_admin
        self._auth = auth
        self._project_id = project_id

    async def verify(self, token: str) -> str:
        def resolve() -> str:
            name = f"dang-mobile-{self._project_id}"
            try:
                app = self._firebase.get_app(name)
            except ValueError:
                try:
                    app = self._firebase.initialize_app(options={"projectId": self._project_id}, name=name)
                except ValueError:
                    app = self._firebase.get_app(name)
            # Identity must still be active. A certificate failure is not invalid-user evidence.
            claims = self._auth.verify_id_token(token, app=app, check_revoked=True)
            return claims.get("uid") or claims.get("sub")

        try:
            async with asyncio.timeout(8):
                uid = await asyncio.to_thread(resolve)
        except self._auth.CertificateFetchError as exc:
            raise MobileLinkUnavailable("Firebase verification unavailable") from exc
        except (self._auth.InvalidIdTokenError, self._auth.RevokedIdTokenError,
                self._auth.UserDisabledError, self._auth.UserNotFoundError) as exc:
            raise InvalidFirebaseSession("Firebase session is not valid") from exc
        except Exception as exc:
            raise MobileLinkUnavailable("Firebase verification unavailable") from exc
        if not isinstance(uid, str) or not uid or uid.strip() != uid or len(uid) > 128:
            raise InvalidFirebaseSession("Firebase session is not valid")
        return uid


def configured_mobile_link() -> FirebaseUidVerifier | None:
    raw = os.getenv("DANG_MOBILE_REQUIRE_FIREBASE_LINK", "false").strip().lower()
    if raw not in {"true", "false"}:
        raise RuntimeError("DANG_MOBILE_REQUIRE_FIREBASE_LINK must be true or false")
    if raw == "false":
        return None
    return FirebaseAdminUidVerifier(os.getenv("DANG_FIREBASE_PROJECT_ID", "").strip())


async def verify_mobile_link(
    *, token: str, verifier: FirebaseUidVerifier, supabase_client, expected_user: UUID,
) -> bool:
    if not _ID_TOKEN.fullmatch(token):
        raise InvalidFirebaseSession("Firebase session is not valid")
    uid = await verifier.verify(token)
    if not isinstance(uid, str) or not uid or uid.strip() != uid or len(uid) > 128:
        raise InvalidFirebaseSession("Firebase session is not valid")
    try:
        # This RPC is sourced from the audited Firebase identity-link rollout.
        mapped = await supabase_client.rpc(
            "resolve_firebase_supabase_user_id", {"p_firebase_uid": uid},
        )
        if mapped is None or mapped == []:
            return False
        if isinstance(mapped, list):
            if len(mapped) != 1:
                raise ValueError
            mapped = mapped[0]
        if isinstance(mapped, dict):
            if set(mapped) != {"resolve_firebase_supabase_user_id"}:
                raise ValueError
            mapped = mapped["resolve_firebase_supabase_user_id"]
        return UUID(str(mapped)) == expected_user
    except (httpx.HTTPError, ValueError, TypeError):
        raise MobileLinkUnavailable("Firebase linkage unavailable") from None
