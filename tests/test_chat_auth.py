from __future__ import annotations

import pytest
from firebase_admin import auth as firebase_auth

from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
    FirebaseTokenVerifier,
)


def _verifier(claims=None, error=None, captured=None):
    app = object()

    def app_factory(project_id):
        if captured is not None:
            captured["project_id"] = project_id
        return app

    def token_verifier(token, *, app, check_revoked):
        if captured is not None:
            captured.update(
                token=token,
                app=app,
                check_revoked=check_revoked,
            )
        if error is not None:
            raise error
        return claims

    return FirebaseTokenVerifier(
        "dang-firebase-project",
        app_factory=app_factory,
        token_verifier=token_verifier,
    )


@pytest.mark.asyncio
async def test_firebase_verifier_checks_revocation_and_uses_configured_project():
    captured = {}
    verifier = _verifier({"uid": "firebase-user-123"}, captured=captured)

    assert await verifier.verify("signed-id-token") == "firebase-user-123"
    assert captured["project_id"] == "dang-firebase-project"
    assert captured["token"] == "signed-id-token"
    assert captured["check_revoked"] is True
    assert captured["app"] is not None


@pytest.mark.asyncio
async def test_firebase_verifier_accepts_subject_claim_fallback():
    verifier = _verifier({"sub": "firebase-subject"})

    assert await verifier.verify("signed-id-token") == "firebase-subject"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        {},
        {"uid": ""},
        {"uid": " "},
        {"uid": " firebase-user "},
        {"uid": "x" * 129},
        {"uid": 123},
        [],
    ],
)
async def test_firebase_verifier_rejects_invalid_uid_claims(claims):
    verifier = _verifier(claims)

    with pytest.raises(ChatAuthenticationError, match="UID|claims"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["", "x" * 16_385])
async def test_firebase_verifier_rejects_empty_or_oversized_tokens(token):
    verifier = _verifier({"uid": "firebase-user"})

    with pytest.raises(ChatAuthenticationError, match="token is invalid"):
        await verifier.verify(token)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        firebase_auth.InvalidIdTokenError("invalid"),
        firebase_auth.RevokedIdTokenError("revoked"),
        firebase_auth.UserDisabledError("disabled"),
    ],
)
async def test_firebase_verifier_rejects_invalid_revoked_and_disabled_users(error):
    verifier = _verifier(error=error)

    with pytest.raises(ChatAuthenticationError, match="invalid, expired, revoked, or disabled"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
async def test_firebase_verifier_fails_closed_when_verification_service_is_unavailable():
    verifier = _verifier(error=RuntimeError("credential service unavailable"))

    with pytest.raises(ChatAuthenticationUnavailableError, match="temporarily unavailable"):
        await verifier.verify("signed-id-token")


@pytest.mark.parametrize("project_id", ["", " ", " dang-project", "dang-project "])
def test_firebase_verifier_rejects_untrimmed_project_id(project_id):
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier(project_id)


def test_firebase_verifier_requires_project_id():
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier("")
